"""One isolated batch. The paired mode never warms up, scores or exports embeddings."""

import json
import os
from pathlib import Path
import platform
import sys
from time import perf_counter_ns
from contextlib import nullcontext

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from aetheros.retrieval.v2.diversify import AblationRanker  # noqa: E402
from scripts.ci import paired_bge as bge, paired_worker as base  # noqa: E402


ALL = "SLFDHPE"
DENSE = "DHPE"


def validate(plan, dense):
    if (plan not in (ALL, *("S" + m for m in ALL[1:]))
            or bool(set(plan).intersection(DENSE)) != dense):
        raise ValueError("invalid trial configuration")


def _once(rankers, query, plan, failure):
    result = {}
    for method in plan:
        status, refs = "ok", []
        if method not in rankers:
            status = failure
        else:
            try:
                refs = rankers[method].search(query, method)
            except TimeoutError:
                status = "timeout"
            except (ValueError, OSError, ArithmeticError):
                status = "error"
        result[method] = {"status": status, "candidates": refs, "digest": base.digest(refs)}
    return result


def measure(batch, plan, embed):
    validate(plan, embed is not None)
    if (type(batch) is not list or not 0 < len(batch) <= 24 or len(batch) % 2
            or any(type(q) is not dict or set(q) != {"query", "target", "files"} for q in batch)):
        raise ValueError("invalid projections")
    indices, slots = [], []
    for offset in range(0, len(batch), 2):
        a, b = batch[offset:offset + 2]
        files, target = a["files"], a["target"]
        if files != b["files"] or target != b["target"] or a["query"] == b["query"]:
            raise ValueError("unpaired snapshot")
        start = perf_counter_ns()
        basic = AblationRanker(files, target)
        build = {"lexical": perf_counter_ns() - start}
        rankers = {m: basic for m in plan if m not in DENSE}
        if embed is not None:
            start = perf_counter_ns()
            try:
                full = AblationRanker(files, target, embed)
                rankers.update({m: full for m in plan if m in DENSE})
            except TimeoutError:
                build["failure"] = "timeout"
            except (ValueError, OSError, ArithmeticError):
                build["failure"] = "error"
            build["dense"] = perf_counter_ns() - start
        indices.append(build)
        for query in (a["query"], b["query"]):
            if plan != ALL:
                slots.append(_once(rankers, query, plan, build.get("failure")))
                continue
            # Six passes rotate the initial offset across all 24 queries.
            row = base._query(rankers, query, len(slots))
            for method in set(plan) - rankers.keys():
                row[method] = {"status": build["failure"], "ns": [], "digest": None}
            slots.append(row)
    return {"indices": indices, "slots": slots} if plan == ALL else {"rankings": slots}


def main(plan):
    dense = bool(set(plan).intersection(DENSE))
    validate(plan, dense)
    if os.listdir("/sys/class/net") != ["lo"]:
        raise ValueError("unexpected worker environment")
    raw = sys.stdin.buffer.read(base.MAX_INPUT + 1)
    if len(raw) > base.MAX_INPUT:
        raise ValueError("batch too large")
    with (bge.local_encoder() if dense else nullcontext((None, None))) as (embed, model):
        data = measure(json.loads(raw), plan, embed)
        if plan == ALL:
            model.update(calls=embed.calls, texts=embed.texts)
            data.update(model=model, vectors=embed.snapshot, python=platform.python_version(),
                        machine=platform.machine(),
                        peak_bytes=int(Path("/sys/fs/cgroup/memory.peak").read_text()))
        print(json.dumps(data, separators=(",", ":"), allow_nan=False))


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except Exception:
        raise SystemExit(1) from None
