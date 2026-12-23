"""R4-10 offline trajectory collection and post-seal grading."""
import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import ten_study as study
from aetheros.history.admission import require
from aetheros.history.snapshot import digest


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="mode", required=True)
    for stage in ("admit", "encode", "freeze", "generate", "judge", "replay", "verify"):
        cmd = commands.add_parser(stage, allow_abbrev=False)
        cmd.add_argument("--repo", required=True, type=Path)
        if stage in ("admit", "encode", "judge"):
            cmd.add_argument("--output", type=Path, required=True)
        if stage in ("admit", "encode", "freeze"):
            continue
        cmd.add_argument("--plan-sha256", required=True)
        cmd.add_argument("--batch", required=True, type=Path)
        if stage == "generate":
            cmd.add_argument("--indices", type=Path, required=True)
            continue
        cmd.add_argument("--batch-sha256", required=True)
        if stage != "judge":
            cmd.add_argument("--report", type=Path, required=True)
            cmd.add_argument("--report-sha256", required=True)
    args = parser.parse_args()
    repo, cat = args.repo.resolve(), study.catalog
    if args.mode == "admit":
        args.output.mkdir(mode=0o700)
        for case in cat.cohort():
            study.save(args.output / (case.key+".json"), case.admit(repo))
        return dict(admitted=len(cat.KEYS))
    if args.mode == "encode":
        args.output.mkdir(mode=0o700)
        study.save(args.output / "catalog.json", cat.checked(repo, cat.PUBLIC, study.CATALOG))
        cat.encode(repo, args.output, study.CATALOG)
        return dict(encoded=len(cat.KEYS))
    if args.mode == "freeze":
        cat.checked(repo, cat.PUBLIC, study.CATALOG)
        path = cat.PUBLIC / "plan.json"
        study.save(path, study.policy())
        return dict(plan_sha256=digest(path.read_bytes()))
    if args.mode == "generate":
        return dict(batch_sha256=asyncio.run(study.generate(repo, args.indices, args.batch, args.plan_sha256)))
    if args.mode == "judge":
        return dict(report_sha256=study.judge(repo, args.plan_sha256, args.batch, args.batch_sha256,
                                               args.output))
    report = study.s.pair_protocol.load_checked(args.report, args.report_sha256)
    require(args.mode in ("replay", "verify"), "unexpected mode")
    return study.replay(repo, args.plan_sha256, args.batch, args.batch_sha256,
                        report, args.mode == "verify")


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2))
