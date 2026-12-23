"""Replay sealed development failures and test one rule. No additional inference."""
import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import eleven_recovery as rule
from aetheros.history import eleven_revisit as dev
from aetheros.history.snapshot import digest


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("action", choices=("collect", "judge", "verify", "replay"))
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seal")
    parser.add_argument("--grade-sha256")
    args = parser.parse_args()
    repo, folder = args.repo.resolve(), args.output
    sealed, graded = folder/"recovery.json", folder/"recovery-grade.json"
    if args.action == "collect":
        asyncio.run(rule.public(repo, folder))
        return dict(seal=digest(sealed.read_bytes()))
    if not args.seal or args.action != "judge" and not args.grade_sha256:
        parser.error("supply the development seal and, for verification, the grade hash")
    load = dev.s.pair_protocol.load_checked
    records = load(sealed, args.seal)
    execute = args.action == "verify"
    jobs = asyncio.run(rule.public(repo, recorded=records, execute=execute))
    if args.action == "judge":
        dev.study.save(folder/"recovery-grade.started", dict(seal=args.seal))
        scores = dev.judge(repo, jobs, args.seal)
        scores["recovery_sha256"] = scores.pop("revisit_sha256")
        dev.study.save(graded, scores)
    else:
        expected = load(graded, args.grade_sha256)
        dev.require("revisit_sha256" not in expected, "ambiguous seal")
        expected["revisit_sha256"] = expected.pop("recovery_sha256")
        scores = dev.judge(repo, jobs, args.seal, expected, execute)
    return dict(development_only=True, sha256=digest(graded.read_bytes()),
                outcomes={k: v["status"] for k, v in scores["grades"].items()})


if __name__ == "__main__":
    print(json.dumps(main(), indent=2))
