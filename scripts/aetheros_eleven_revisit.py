"""Separate, unscored development experiment on failed paths. Only collect runs a model."""
import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import eleven_revisit as dev
from aetheros.history.snapshot import digest


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("action", choices=("collect", "judge", "verify", "replay"))
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--batch-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seal")
    parser.add_argument("--grade-sha256")
    args = parser.parse_args()
    repo, folder, batch = args.repo.resolve(), args.output, args.batch_sha256
    sealed, graded = folder/"revisit.json", folder/"revisit-grade.json"
    if args.action == "collect":
        asyncio.run(dev.collect(repo, batch, folder))
        return dict(seal=digest(sealed.read_bytes()))
    if not args.seal or args.action != "judge" and not args.grade_sha256:
        parser.error("supply the development seal and, for verification, the grade hash")
    load = dev.s.pair_protocol.load_checked
    records = load(sealed, args.seal)
    execute = args.action == "verify"
    jobs = asyncio.run(dev.collect(repo, batch, recorded=records, execute=execute))
    if args.action == "judge":
        dev.study.save(folder/"revisit-grade.started", dict(seal=args.seal))
        scores = dev.judge(repo, jobs, args.seal)
        dev.study.save(graded, scores)
    else:
        scores = dev.judge(repo, jobs, args.seal, load(graded, args.grade_sha256), execute)
    return dict(development_only=True, sha256=digest(graded.read_bytes()),
                outcomes={k: v["status"] for k, v in scores["grades"].items()})


if __name__ == "__main__":
    print(json.dumps(main(), indent=2))
