"""R4-05 offline CLI. Only 'generate' can dispatch a local model."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import pair_agent as agent, pair_batch as batch, pair_protocol as policy
from aetheros.history.snapshot import digest


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_subparsers(dest="mode", required=True)
    for mode in ("freeze", "check", "generate", "seal", "judge", "close", "replay"):
        cmd = modes.add_parser(mode, allow_abbrev=False)
        cmd.add_argument("--repos", type=Path, required=mode != "check",
                         help="Three-repository directory, or the humanize Git path in pilot mode")
        cmd.add_argument("--plan", type=Path, required=mode in ("check", "freeze"))
        if mode == "freeze":
            continue
        cmd.add_argument("--sha256", required=mode == "check", help="Approved plan file SHA-256")
        if mode == "check":
            continue
        cmd.add_argument("--pilot", action="store_true", help="Use only humanize #320")
        cmd.add_argument("--batch", type=Path, required=True)
        if mode in ("judge", "close", "replay"):
            cmd.add_argument("--batch-sha256", required=True)
            cmd.add_argument("--report" if mode == "replay" else "--output", type=Path, required=True)
        if mode == "replay":
            cmd.add_argument("--report-sha256", required=True)

    args = parser.parse_args()
    repo = args.repos
    if args.mode == "freeze":
        ready = policy.preflight(repo, images=True)
        return dict(plan_sha256=policy.freeze(args.plan), ready=ready)
    pilot = getattr(args, "pilot", False)
    if pilot:
        if args.plan or args.sha256:
            parser.error("the pilot is separate from the formal plan")
        plan = policy.pilot_policy(agent.view("P0", repo))
    else:
        if not args.plan or not args.sha256:
            parser.error("formal runs require --plan and --sha256")
        plan = policy.check(args.plan, args.sha256)
        if args.mode == "check":
            return dict(status="frozen", slots=plan["schedule"], dispatched=0,
                        preflight=policy.preflight(repo, images=True) if repo else None)
        if args.mode == "generate":
            policy.preflight(repo, images=True)

    folder = args.batch
    if args.mode == "generate":
        return dict(batch_sha256=asyncio.run(batch.generate(repo, folder, plan, pilot)))
    if args.mode == "seal":
        return dict(batch_sha256=batch.seal_interrupted(folder, plan, pilot))
    approved = args.batch_sha256
    if args.mode in ("judge", "close"):
        report = batch.judge(repo, folder, approved, plan, pilot, args.output,
                             closing=args.mode == "close")
        return dict(report_sha256=digest((args.output / "report.json").read_bytes()),
                    summary=report["summary"])
    frozen = policy.load_checked(folder / "frozen.json", approved)
    report = policy.load_checked(args.report, args.report_sha256)
    return batch.replay(repo, frozen, approved, plan, pilot, report)


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2, allow_nan=False))
