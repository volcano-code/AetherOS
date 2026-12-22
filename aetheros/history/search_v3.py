"""R4-08. Precompute local dense similarities, replay hybrid ranks without Ollama."""

from fractions import Fraction
from hashlib import sha256
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import monotonic_ns
from uuid import uuid4

from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.ledger.models import canonical_json
from scripts import aetheros_bge_worker as worker
from scripts.ci import paired_bge as bge, paired_container as container
from scripts.ci import retrieval_transport as docker

from . import function_search as fs
from .admission import require
from .admit_runner import fingerprint, hashes

IMAGE = "sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64"
MODELS = Path("/usr/share/ollama/.ollama/models")
OLLAMA = Path("/usr/local/bin/ollama")
WORKERS = ("scripts/aetheros_bge_worker.py", "scripts/ci/paired_bge.py")
SOURCES = [*WORKERS, "scripts/ci/paired_container.py", "scripts/ci/retrieval_transport.py",
           "aetheros/history/search_v3.py", "aetheros/history/function_search.py",
           "aetheros/retrieval/index.py"]
DEPTH = 24
RRF = 8
CPU_STACK = "07ed6bd83efdc3804a8bb83c249d11ddd1fc7cca290edcc0a553678ac667132c"


def _run(payload):
    # Reuse the frozen read-only mount checks, bounded transport and cleanup.
    mounts, meta = container._mounts(IMAGE, True, MODELS, OLLAMA, WORKERS)
    require(fingerprint(dict(ollama=meta["ollama_sha256"], libraries=meta["libraries"])) == CPU_STACK,
            "different Ollama CPU stack")
    binds = [f"--mount=type=bind,src={src},dst={dst},readonly" for dst, src in mounts.items()]
    cmd = ["-IB", "/opt/runner/" + WORKERS[0]]
    name = "aetheros-bge-" + uuid4().hex
    label = "io.aetheros.run=" + name
    with TemporaryDirectory() as profile:
        try:
            cid = docker._control(
                profile, "create", "--interactive", "--pull=never", "--name", name,
                "--label", label, "--network=none", "--read-only", "--user=65532:65532",
                "--security-opt=no-new-privileges", "--cap-drop=ALL", "--log-driver=none",
                "--pids-limit=192", "--memory=6g", "--memory-swap=6g", "--cpus=8",
                "--tmpfs=/tmp:" + container.TMPFS, "--workdir=/tmp", *binds,
                "--entrypoint", container.PYTHON, IMAGE, *cmd,
            ).decode("ascii")
            require(re.fullmatch("[0-9a-f]{64}", cid), "bad container identity")
        except BaseException:
            found = docker._control(profile, "ps", "-aq", "--no-trunc", "--filter",
                                    "name=^/" + name + "$", "--filter", "label=" + label).decode()
            if re.fullmatch("[0-9a-f]{64}", found):
                docker._remove(profile, found)
            raise
        try:
            item, = parse_protocol_json(docker._control(profile, "container", "inspect", cid))
            container._verify(item, cid, IMAGE, cmd, mounts)
            result = container._exchange(profile, cid, payload)
            item, = parse_protocol_json(docker._control(profile, "container", "inspect", cid))
            state = item["State"]
            require(state["Status"] == "exited" and state["ExitCode"] == 0 and not state["OOMKilled"]
                    and not item["RestartCount"] and meta["worker_sha256"] == container.worker_digest(WORKERS),
                    "unconfirmed encoder run")
            return parse_protocol_json(result)
        finally:
            docker._remove(profile, cid)


def _project(task):
    require(type(task.issue) is str and task.issue.strip() and len(task.issue.encode()) <= 2048
            and "\0" not in task.issue and type(task.revision) is str
            and re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}", task.revision)
            and type(task.files) is dict and 1 <= len(task.files) <= 32
            and all(type(p) is str and len(p) <= 256 for p in task.files), "invalid parent inputs")
    words = sorted(set(fs._tokens(task.issue)) - fs._STOP)
    docs = list(fs._functions(task.files, task.revision, fs._terms(words)))
    require(1 <= len(docs) <= worker.LIMIT, "out of bounds function count")
    payload = canonical_json([task.issue] + [d.text for d in docs]).encode()
    require(len(payload) <= worker.MAX_INPUT, "oversized embedding request")
    return docs, words, payload


def profile():
    return dict(model=bge.MODEL, artifacts=dict(bge.MODEL_FILES), dimension=bge.DIMENSION,
                options=dict(bge.OPTIONS), truncate=False, network="none", image=IMAGE,
                workers_sha256=container.worker_digest(WORKERS), cpu_stack_sha256=CPU_STACK,
                limit=worker.LIMIT, batch=worker.BATCH, scale=worker.SCALE,
                embedding="issue vs qualified function name LF excerpt, float32 cosine",
                fusion="equal RRF over reranked sparse hybrid and positive dense ranks",
                depth=DEPTH, offset=RRF)


def _binding(task):
    return fingerprint(dict(profile=profile(), parent=task.revision, files=hashes(task.files),
                            issue=task.issue))


def precompute(task):
    """One cold, networkless encoder job. No target, tests, fix or writable path is used."""
    start = monotonic_ns()
    _, _, payload = _project(task)
    result = _run(payload)
    record = dict(result, binding_sha256=_binding(task),
                  elapsed_ms=(monotonic_ns() - start) // 1_000_000)
    record["sha256"] = fingerprint(record)
    replay(task, record)
    return record


def _validate(task, record, count, payload):
    fields = {"binding_sha256", "elapsed_ms", "encode_ms", "calls", "version",
              "input_sha256", "vectors_sha256", "cosines", "sha256"}
    require(type(record) is dict and record.keys() == fields
            and record["binding_sha256"] == _binding(task)
            and record["input_sha256"] == sha256(payload).hexdigest()
            and type(record["version"]) is str and re.fullmatch(r"\d+\.\d+\.\d+", record["version"])
            and type(record["vectors_sha256"]) is str
            and re.fullmatch("[0-9a-f]{64}", record["vectors_sha256"])
            and all(type(record[k]) is int for k in ("encode_ms", "elapsed_ms", "calls"))
            and record["calls"] == 1 + (count + worker.BATCH - 1) // worker.BATCH
            and 0 <= record["encode_ms"] <= record["elapsed_ms"] < 2**53
            and type(record["cosines"]) is list and len(record["cosines"]) == count
            and all(type(n) is int and abs(n) <= worker.SCALE for n in record["cosines"])
            and record["sha256"] == fingerprint({k: v for k, v in record.items() if k != "sha256"}),
            "invalid BGE-M3 evidence")


def _fuse(hybrid, dense):
    scores = {}
    for route in (hybrid, dense):
        for rank, pos in enumerate(route[:DEPTH], 1):
            scores[pos] = scores.get(pos, 0) + Fraction(1, RRF + rank)
    return sorted(scores, key=lambda i: (-scores[i], i))


def routes(task, record, k=3):
    """Recompute ordering from pinned scores. Re-encoding is necessary to audit cosines."""
    require(type(k) is int and 1 <= k <= 20, "invalid depth")
    docs, words, payload = _project(task)
    _validate(task, record, len(docs), payload)
    lexical = fs._bm25(docs, words)
    hybrid = fs._rerank(docs, task.issue, fs._terms(words), lexical, None)
    dense = fs._order(record["cosines"])
    rankings = dict(bm25=fs._order(lexical), hybrid=hybrid, dense=dense, fused=_fuse(hybrid, dense))
    return {name: [docs[i].cite for i in ranking[:k]] for name, ranking in rankings.items()}


def replay(task, record, k=3):
    return routes(task, record, k)["fused"]
