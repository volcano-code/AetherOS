"""Single Ollama chat in an offline CPU container. No project imports or tool execution."""

from hashlib import file_digest
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic, perf_counter_ns, sleep

MODEL = "qwen3:8b-q4_K_M"
ROUTE = "local-qwen3-v1"
MANIFEST = "manifests/registry.ollama.ai/library/qwen3/8b-q4_K_M"
PIN = "500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41"
IMAGE = "sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64"
OPTIONS = {"temperature": 0, "seed": 42, "num_thread": 8, "num_gpu": 0, "num_ctx": 8192}


def sha(path):
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def files(root):
    manifest = root / MANIFEST
    if manifest.is_symlink() or sha(manifest) != PIN:
        raise ValueError("unexpected model manifest")
    m = json.loads(manifest.read_bytes())
    paths = [manifest]
    for layer in [m["config"], *m["layers"]]:
        path = root / "blobs" / layer["digest"].replace(":", "-")
        if (path.is_symlink() or path.stat().st_size != layer["size"]
                or "sha256:" + sha(path) != layer["digest"]):
            raise ValueError("unexpected model layer")
        paths.append(path)
    return paths


def unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate key")
    return data


def rpc(path, payload=None):
    http = HTTPConnection("127.0.0.1", 11434, timeout=95)
    try:
        body = json.dumps(payload, allow_nan=False) if payload else None
        http.request("POST" if body else "GET", path, body, {"Content-Type": "application/json"})
        reply = http.getresponse()
        raw = reply.read(131073)
        if len(raw) > 131072 or reply.status != 200:
            raise ValueError("local inference failed")
        return json.loads(raw, object_pairs_hook=unique)
    finally:
        http.close()


def chat(payload):
    files(Path("/models"))
    env = {"HOME": "/tmp", "PATH": "/opt/bin:/usr/bin:/bin", "OLLAMA_MODELS": "/models",
           "OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_NO_CLOUD": "1", "OLLAMA_NUM_PARALLEL": "1"}
    with subprocess.Popen(["/opt/bin/ollama", "serve"], env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
        try:
            deadline = monotonic() + 10
            while True:
                try:
                    version = rpc("/api/version")["version"]
                    break
                except ConnectionRefusedError:
                    if monotonic() >= deadline or proc.poll() is not None:
                        raise TimeoutError from None
                    sleep(.05)
            entry, = rpc("/api/tags")["models"]
            if entry["digest"] != PIN or entry["name"] != MODEL:
                raise ValueError("unexpected model")
            start = perf_counter_ns()
            result = rpc("/api/chat", payload)
            return {"version": version, "manifest": PIN, "response": result,
                    "elapsed_ns": perf_counter_ns() - start}
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                raise


if __name__ == "__main__":
    try:
        raw = sys.stdin.buffer.read(65537)
        if len(raw) > 65536 or os.listdir("/sys/class/net") != ["lo"]:
            raise ValueError
        print(json.dumps(chat(json.loads(raw)), allow_nan=False))
    except Exception:
        raise SystemExit(1) from None
