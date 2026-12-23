"""Verify evidence. --repo replays retrieval and model receipts. --execute also reruns isolated tests."""
import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import ten_interrupted, ten_recount, ten_study as study
from aetheros.history.admission import require
from aetheros.history.snapshot import digest
from scripts import aetheros_ten_development as development


def verify(repo=None, execute=False, transfer=False):
    if transfer:
        from aetheros.history import path_recount as counter, path_study as experiment
        folder = experiment.PUBLIC
        controls, cohort = experiment.validate_controls, experiment.cohort
    else:
        counter, experiment = ten_recount, ten_interrupted
        folder = study.PUBLIC
        controls, cohort = study.catalog.controls, study.catalog.cohort
    catalog, _, frozen, report = counter.checked()
    require(repo or not execute, "local sources needed for isolated execution")
    detail = {}
    if repo:
        experiment.replay(repo, frozen["plan_sha256"], folder, report["batch_sha256"], report,
                          execute and not transfer)
        if transfer and execute:
            detail = counter.execute(repo, catalog, frozen, report)
    if execute:
        seen = set()
        controls(catalog["controls"], seen)
        for case in cohort():
            before = catalog["controls"][case.key]
            runs = case.admit(repo)
            for side in ("parent", "fixed"):
                for old, new in zip([before["public"][side], *before[side]],
                                    [runs["public"][side], *runs[side]], strict=True):
                    require(study.s.equivalent(new) == study.s.equivalent(old)
                            and new["run_id"] not in seen, "changed admission")
                    seen.add(new["run_id"])
            print(case.key, "controls reproduced", flush=True)
        if not transfer:
            asyncio.run(development.run(repo, folder, study.s._read(folder/"development.json")))
    return dict(index=digest((folder/"SHA256SUMS").read_bytes()), replay=bool(repo),
                executed=execute, summary=report["summary"], **detail)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, help="existing parent directory of ComfyUI and AutoResearchClaw")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--transfer", action="store_true", help="check only the transfer cohort")
    args = parser.parse_args()
    if args.execute and not args.repo:
        parser.error("--execute requires --repo")
    print(json.dumps(verify(args.repo, args.execute, args.transfer), indent=2))
