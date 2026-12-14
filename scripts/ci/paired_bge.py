"""Inside the air-gapped retrieval container: one local Ollama CPU encoder, no pulls."""

from base64 import b64decode, b64encode
from contextlib import contextmanager
from hashlib import file_digest, sha256
from http.client import HTTPConnection, HTTPException
import json
import math
from pathlib import Path
import struct
import subprocess
from time import monotonic, perf_counter_ns, sleep


MODEL = "bge-m3:latest"
MANIFEST = "manifests/registry.ollama.ai/library/bge-m3/latest"
LAYERS = (
    "0c4c9c2a325fb1cdafec606e6809cb745f1cb26a6d919994400d27372303e276",
    "daec91ffb5dd0c27411bd71f29932917c49cf529a641d0168496c3a501e3062c",
    "a406579cd136771c705c521db86ca7d60a6f3de7c9b5460e6193a2df27861bde",
)
MODEL_FILES = {
    MANIFEST: "7907646426070047a77226ac3e684fbbe8410524f7b4a74d02837e43f2146bab",
    **{"blobs/sha256-" + digest: digest for digest in LAYERS},
}
PROBE = ["A subtitle should match the viewer's language.", "An audio stream carries sound."]
OPTIONS = {"num_thread": 8, "num_gpu": 0, "num_ctx": 2048}
DIMENSION = 1024
FORMAT = struct.Struct("<1024f")
MAX_RESPONSE = 1024 * 1024


def verify(root: Path):
    for name, digest in MODEL_FILES.items():
        with (root / name).open("rb") as layer:
            if file_digest(layer, "sha256").hexdigest() != digest:
                raise ValueError("encoder artifact changed")


def _unique(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate JSON key")
    return fields


def _invalid(_):
    raise ValueError("invalid JSON number")


def rpc(path, payload=None):
    """No proxy or redirect handling. Only the container's own loopback is reachable."""
    conn = HTTPConnection("127.0.0.1", 11434, timeout=30)
    try:
        body = None if payload is None else json.dumps(payload, allow_nan=False)
        conn.request("GET" if body is None else "POST", path, body, {"Content-Type": "application/json"})
        reply = conn.getresponse()
        raw = reply.read(MAX_RESPONSE + 1)
        if reply.status != 200 or len(raw) > MAX_RESPONSE:
            raise ValueError("encoder request failed")
        return json.loads(raw, object_pairs_hook=_unique, parse_constant=_invalid)
    except (HTTPException, RecursionError) as exc:
        raise ValueError("malformed embedding response") from exc
    finally:
        conn.close()


def vectors(reply, count):
    if type(reply) is not dict:
        raise ValueError("invalid embedding envelope")
    data = reply.get("embeddings")
    if reply.get("model") != MODEL or type(data) is not list or not data or len(data) != count:
        raise ValueError("unexpected encoder response")
    for row in data:
        if (type(row) is not list or len(row) != DIMENSION
                or any(type(x) not in (int, float) or not math.isfinite(x) for x in row)
                or not math.isclose(math.hypot(*row), 1, abs_tol=1e-4)):
            raise ValueError("expected finite unit embeddings")
    return data


def key(text):
    return sha256(text.encode()).hexdigest()


def recover(snapshot, texts):
    """Replay the exact float32 inputs to cosine ranking, without a model."""
    try:
        rows = [list(FORMAT.unpack(b64decode(snapshot[key(t)], validate=True))) for t in texts]
    except (KeyError, struct.error, TypeError) as exc:
        raise ValueError("incomplete embedding snapshot") from exc
    return vectors({"model": MODEL, "embeddings": rows}, len(texts))


class Encoder:
    def __init__(self):
        self.snapshot = {}
        self.calls = self.texts = 0

    def __call__(self, texts):
        self.calls += 1
        self.texts += len(texts)
        result = rpc("/api/embed", {"model": MODEL, "input": texts,
                                    "truncate": False, "options": OPTIONS})
        batch = []
        for text, vector in zip(texts, vectors(result, len(texts)), strict=True):
            raw = FORMAT.pack(*vector)
            # Store the first observation for replay only. Never reuse it during measurement.
            self.snapshot.setdefault(key(text), b64encode(raw).decode("ascii"))
            batch.append(list(FORMAT.unpack(raw)))
        return batch


@contextmanager
def local_encoder():
    verify(Path("/models"))
    env = {"HOME": "/tmp", "PATH": "/opt/bin:/usr/bin:/bin", "OLLAMA_MODELS": "/models",
           "OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_NO_CLOUD": "1",
           "OLLAMA_NUM_PARALLEL": "1", "OLLAMA_KEEP_ALIVE": "10m"}
    started = perf_counter_ns()
    with subprocess.Popen(["/opt/bin/ollama", "serve"], env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
        try:
            deadline = monotonic() + 15
            while True:
                try:
                    version = rpc("/api/version")["version"]
                    break
                except ConnectionRefusedError:
                    if monotonic() >= deadline or proc.poll() is not None:
                        raise TimeoutError("encoder startup failed") from None
                    sleep(.05)
            entry, = rpc("/api/tags")["models"]
            if entry["name"] != MODEL or entry["digest"] != MODEL_FILES[MANIFEST]:
                raise ValueError("unexpected model inventory")
            encoder = Encoder()
            ready = perf_counter_ns()
            a, b = encoder(PROBE)
            if a == b:
                raise ValueError("constant encoder")
            yield encoder, {"version": version, "startup_ns": ready - started,
                            "probe_ns": perf_counter_ns() - ready}
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                raise
