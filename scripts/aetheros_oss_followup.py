"""Separately registered R4-06 replication. Never resumes the R4-05 primary batch."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import pair_followup as study, followup_grade
from aetheros.history.admission import require
from aetheros.history.pilot_batch import save
from aetheros.history.snapshot import digest


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("register")
    for mode in ("generate", "judge", "replay"):
        cmd = modes.add_parser(mode, allow_abbrev=False)
        cmd.add_argument("--repos", type=Path, required=True)
        cmd.add_argument("--batch", type=Path, required=True)
        cmd.add_argument("--sha256", required=True)
        if mode != "generate":
            cmd.add_argument("--batch-sha256", required=True)
            cmd.add_argument("--output" if mode == "judge" else "--report", type=Path, required=True)
        if mode == "replay":
            cmd.add_argument("--report-sha256", required=True)
    args = parser.parse_args()
    if args.mode == "register":
        study.POLICY.parent.mkdir(exist_ok=True)
        save(study.POLICY, study.protocol())
        return dict(plan_sha256=digest(study.POLICY.read_bytes()))
    study.check(args.sha256)
    if args.mode == "generate":
        return dict(batch_sha256=asyncio.run(study.generate(args.repos, args.batch, args.sha256)))
    approved = args.batch_sha256
    if args.mode == "judge":
        report = followup_grade.judge(args.repos, args.batch, approved, args.output)
        return dict(report_sha256=digest((args.output / "report.json").read_bytes()),
                    summary=report["summary"])
    frozen = study.base.load_checked(args.batch / "frozen.json", approved)
    study.reconstruct(args.repos, frozen)
    report = study.base.load_checked(args.report, args.report_sha256)
    grades = report["grades"]
    expected = dict(batch_sha256=approved, grades=grades, **followup_grade.score(frozen, approved, grades))
    require(study.fingerprint(report) == study.fingerprint(expected), "inconsistent replication")
    return expected["summary"]


if __name__ == "__main__":
    print(json.dumps(main(), indent=2, allow_nan=False))
