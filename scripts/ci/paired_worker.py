"""One isolated stdin batch. Only query, target and file map cross the label boundary."""

from contextlib import nullcontext
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import sys
from time import perf_counter_ns

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import paired_bge as bge
else:
    from scripts.ci import paired_bge as bge

from aetheros.retrieval.v2.rank import Ranker  # noqa: E402


WARM_ROUNDS = 5
MAX_INPUT = 128 * 1024


def digest(candidates):
    raw = json.dumps(candidates, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                     allow_nan=False)
    return sha256(raw.encode()).hexdigest()


def _query(rankers, query, offset):
    strategies = list(rankers)
    slots = {s: {"status": "ok", "ns": [], "digest": None} for s in strategies}
    for step in range(WARM_ROUNDS + 1):
        # After the first pass, each method visits each of the five positions once.
        start = (offset + step) % len(strategies)
        for strategy in strategies[start:] + strategies[:start]:
            slot = slots[strategy]
            if slot["status"] != "ok":
                continue
            then = perf_counter_ns()
            try:
                ranked = rankers[strategy].search(query, strategy)
            except TimeoutError:
                slot["status"] = "timeout"
            except (ValueError, OSError, ArithmeticError):
                slot["status"] = "error"
            finally:
                slot["ns"].append(perf_counter_ns() - then)
            if slot["status"] == "ok":
                fingerprint = digest(ranked)
                if step and fingerprint != slot["digest"]:
                    slot["status"] = "error"
                slot["digest"] = fingerprint
            if slot["status"] != "ok":
                slot["digest"] = None
    return slots


def measure(projected: list, embed):
    if (type(projected) is not list or not 0 < len(projected) <= 24 or len(projected) % 2
            or any(type(q) is not dict or set(q) != {"query", "target", "files"}
                   for q in projected)):
        raise ValueError("bad projected batch")
    indices, slots = [], []
    for i in range(0, len(projected), 2):
        first, second = projected[i:i + 2]
        files, target = first["files"], first["target"]
        if (second["files"] != files or second["target"] != target
                or first["query"] == second["query"]):
            raise ValueError("unpaired snapshot")
        start = perf_counter_ns()
        basic = Ranker(files, target)
        build = {"lexical": perf_counter_ns() - start}
        rankers = dict.fromkeys("SLF", basic)
        if embed:
            start = perf_counter_ns()
            try:
                full = Ranker(files, target, embed)
                rankers.update(D=full, H=full)
            except TimeoutError:
                build["failure"] = "timeout"
            except (ValueError, OSError, ArithmeticError):
                build["failure"] = "error"
            build["dense"] = perf_counter_ns() - start
        indices.append(build)
        for request in (first, second):
            row = _query(rankers, request["query"], len(slots))
            if "failure" in build:
                for method in ("D", "H"):
                    row[method] = {"status": build["failure"], "ns": [], "digest": None}
            slots.append(row)
    return {"indices": indices, "slots": slots}


def main():
    if sys.argv[1:] not in ([], ["--dense"]) or os.listdir("/sys/class/net") != ["lo"]:
        raise ValueError("unexpected worker environment")
    raw = sys.stdin.buffer.read(MAX_INPUT + 1)
    if len(raw) > MAX_INPUT:
        raise ValueError("batch too large")
    batch = json.loads(raw)
    with (bge.local_encoder() if sys.argv[1:] else nullcontext((None, None))) as (embed, model):
        result = measure(batch, embed)
        if embed:
            model.update(calls=embed.calls, texts=embed.texts)
        result.update(model=model, vectors=embed.snapshot if embed else {},
                      python=platform.python_version(), machine=platform.machine(),
                      peak_bytes=int(Path("/sys/fs/cgroup/memory.peak").read_text()))
        print(json.dumps(result, separators=(",", ":"), allow_nan=False))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit(1) from None
