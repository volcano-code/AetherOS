"""Seal or judge the interrupted R4-10 ledger. No generation or retries."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import ten_interrupted


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="mode", required=True)
    for stage in ("seal", "judge"):
        cmd = commands.add_parser(stage, allow_abbrev=False)
        cmd.add_argument("--repo", type=Path, required=True)
        cmd.add_argument("--plan-sha256", required=True)
        cmd.add_argument("--batch", type=Path, required=True)
        if stage == "judge":
            cmd.add_argument("--batch-sha256", required=True)
            cmd.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    repo = args.repo.resolve()
    if args.mode == "seal":
        return dict(batch_sha256=ten_interrupted.seal(repo, args.plan_sha256, args.batch))
    report = ten_interrupted.judge(repo, args.plan_sha256, args.batch, args.batch_sha256, args.output)
    return dict(report_sha256=report)


if __name__ == "__main__":
    print(json.dumps(main(), indent=2))
