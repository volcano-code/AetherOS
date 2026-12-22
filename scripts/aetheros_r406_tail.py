"""One-use incident record for the R4-06 supplement. Dispatch only untouched C1-A/B.

The original driver exited with status 143 after dispatching D2-B turn 3.
Exact input hashes include the private local read journals. No general resume,
retries, re-approval or alternative plan. The primary batch cannot be supplied.
"""
import argparse
import asyncio
from pathlib import Path
import sys
from time import monotonic_ns

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import pair_followup as study
from aetheros.history.admission import require
from aetheros.history.pair_followup import batch, save, digest, parse_protocol_json

PREFIX = "529ce8d39c1aff580241a60963e5ac3d58e25430ab3ae7e9bd1997e67632c09a"
PLAN = "d29954a177c0af9e34cac7f61561a8ea08caa6544fddb11348d62909edfb68bb"


def record(slot, path):
    if (path / "failure.json").is_file():
        return dict(slot=slot, status="unknown", partial=batch._earlier(path))
    return dict(slot=slot, **{k: parse_protocol_json(batch._regular(path / (k + ".json")))
                             for k in ("trace", "proposal")})


def check_prefix(folder, plan):
    batch._matching(folder / "policy.json", plan)
    schedule = study.pair_score.schedule()
    require([s["id"] for s in schedule[7:]] == ["D2-B", "C1-A", "C1-B"]
            and {p.name for p in folder.iterdir()} == {"policy.json", *(s["id"] for s in schedule[:8])}
            and study.fingerprint(batch._earlier(folder)) == PREFIX, "unexpected or consumed prefix")
    return schedule


async def finish(repo, folder):
    plan = study.check(PLAN)
    with batch._lock(folder):
        schedule = check_prefix(folder, plan)
        study.base.preflight(repo, images=True)
        save(folder / "D2-B/failure.json", dict(slot="D2-B", category="process_interrupted",
                                                exit_code=143, wall_ms=None, prefix_sha256=PREFIX))
        results = [record(s, folder / s["id"]) for s in schedule[:8]]
        for slot in schedule[8:]:
            path = folder / slot["id"]
            require(not path.exists(), "slot already consumed")
            start = monotonic_ns()
            try:
                await batch._generate_slot(repo, slot, path)
            except Exception as exc:
                path.mkdir(mode=0o700, exist_ok=True)
                save(path / "failure.json", dict(slot=slot["id"], category=study.classify(exc),
                                                wall_ms=(monotonic_ns() - start) // 1_000_000))
            row = record(slot, path)
            results.append(row)
            print(slot["id"], row.get("status") or row["proposal"]["status"], flush=True)
        save(folder / "frozen.json", dict(policy=plan, results=results))
    return digest((folder / "frozen.json").read_bytes())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--repos", type=Path, required=True)
    parser.add_argument("--batch", type=Path, required=True)
    args = parser.parse_args()
    print(asyncio.run(finish(args.repos, args.batch)))
