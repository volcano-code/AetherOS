"""R4-08. Access only locally pinned Git objects, model and isolated test images."""
import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import study_v3 as study
from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint
from aetheros.history.pilot_batch import save
from aetheros.history.pilot_review import equivalent
from aetheros.history.snapshot import digest


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = cli.add_subparsers(dest="mode", required=True)
    for mode in ("admit", "freeze", "generate", "judge", "replay", "verify"):
        cmd = modes.add_parser(mode, allow_abbrev=False)
        cmd.add_argument("--repo", required=True, type=Path)
        if mode in ("admit", "freeze"):
            cmd.add_argument("--controls", required=True, type=Path)
        if mode == "admit":
            continue
        cmd.add_argument("--plan", required=True, type=Path)
        if mode == "freeze":
            continue
        cmd.add_argument("--plan-sha256", required=True)
        cmd.add_argument("--batch", type=Path, required=True)
        if mode == "generate":
            continue
        cmd.add_argument("--batch-sha256", required=True)
        if mode == "judge":
            cmd.add_argument("--output", type=Path, required=True)
        else:
            cmd.add_argument("--report", type=Path, required=True)
            cmd.add_argument("--report-sha256", required=True)
    args = cli.parse_args()
    repo = args.repo
    if args.mode == "admit":
        args.controls.mkdir(mode=0o700)
        for case in study.holdout.cohort():
            save(args.controls / (case.key+".json"), case.admit(repo))
        return dict(admitted=True)
    if args.mode == "freeze":
        controls = {c.key: study._read(args.controls / (c.key+".json")) for c in study.holdout.cohort()}
        study.validate_controls(controls, set())
        save(args.plan, dict(protocol=study.policy(repo), controls=controls))
        return dict(plan_sha256=digest(args.plan.read_bytes()))
    plan = study.approved_plan(repo, args.plan, args.plan_sha256)
    if args.mode == "generate":
        return dict(batch_sha256=asyncio.run(study.generate(repo, args.batch, plan, args.plan_sha256)))
    if args.mode == "judge":
        return dict(report_sha256=study.judge(repo, plan, args.plan_sha256, args.batch,
                                              args.batch_sha256, args.output))
    checked = study.pair_protocol.load_checked
    frozen = checked(args.batch / "frozen.json", args.batch_sha256)
    jobs = study.reconstruct(repo, frozen, args.plan_sha256)
    report = checked(args.report, args.report_sha256)
    result = study.score(plan, frozen, args.batch_sha256, report["grades"])
    require(fingerprint(result) == fingerprint(report), "inconsistent report")
    for (case, row, patch), grade in zip(jobs, report["grades"], strict=True):
        if patch is None:
            continue
        first = case.apply(repo, patch, row["proposal"]["candidate_sha256"])
        require((first[0] if first else None) == grade["tree"], "candidate tree changed")
        if args.mode == "verify" and first:
            _, native = case.judge_files(repo)
            runs = case.assess(first[1], native)
            require([equivalent(t) for t in runs] ==
                    [equivalent(t) for t in grade["after"]], "different test observations")
    return report["summary"]


if __name__ == "__main__":
    print(json.dumps(main(), indent=2, allow_nan=False))
