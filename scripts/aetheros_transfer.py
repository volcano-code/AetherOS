"""Offline execution-guided transfer experiment. Collect each position exactly once."""
import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import path_study as study
from aetheros.history.snapshot import digest


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    actions = parser.add_subparsers(dest="mode", required=True)
    for stage in ("freeze", "collect", "seal", "judge", "replay", "verify"):
        cmd = actions.add_parser(stage, allow_abbrev=False)
        cmd.add_argument("--repo", required=True, type=Path)
        if stage == "freeze":
            cmd.add_argument("--controls", required=True, type=Path)
            continue
        cmd.add_argument("--plan-sha256", required=True)
        cmd.add_argument("--batch", type=Path, required=True)
        if stage == "collect":
            cmd.add_argument("--case", choices=study.KEYS, required=True)
        if stage in ("collect", "seal"):
            continue
        cmd.add_argument("--batch-sha256", required=True)
        if stage == "judge":
            cmd.add_argument("--output", type=Path, required=True)
        else:
            cmd.add_argument("--report", type=Path, required=True)
            cmd.add_argument("--report-sha256", required=True)
    args = parser.parse_args()
    repo = args.repo.resolve()
    if args.mode == "freeze":
        record = study.build(repo, {k: study.s._read(args.controls/(k+".json")) for k in study.KEYS})
        path = study.PUBLIC/"plan.json"
        path.parent.mkdir(exist_ok=True)
        study.save(path, record)
        return dict(plan_sha256=digest(path.read_bytes()))
    pin = args.plan_sha256
    if args.mode == "collect":
        asyncio.run(study.collect(repo, pin, args.batch, args.case))
        return dict(case=args.case)
    if args.mode == "seal":
        return dict(batch_sha256=study.seal(repo, pin, args.batch))
    if args.mode == "judge":
        return dict(report_sha256=study.judge(repo, pin, args.batch, args.batch_sha256, args.output))
    report = study.s.pair_protocol.load_checked(args.report, args.report_sha256)
    return study.replay(repo, pin, args.batch, args.batch_sha256, report, args.mode == "verify")


if __name__ == "__main__":
    print(json.dumps(main(), indent=2))
