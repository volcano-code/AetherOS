#!/usr/bin/env python3
"""Verify the prospective report or replay it against six authorized local Git histories."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import blind_score as blind  # noqa: E402
from aetheros.history.admission import save_new  # noqa: E402
from scripts._r4_receipts import archived_format, replay_options  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("verify", "replay", "calibrate", "grade", "regrade"))
    parser.add_argument("--roots", nargs="+", type=Path)
    parser.add_argument("--task", help="show public decision trace for one registered task")
    args = replay_options(parser)
    if args.task and args.command != "verify":
        parser.error("--task requires verify")
    inputs = blind.open_seal()
    path = blind.EV / "report.json"
    if args.command == "verify":
        report = blind.read(path)
        digest = blind.verify(*inputs, report)
        if args.task and args.task not in report["registered"]:
            parser.error("unknown task")
        print(
            json.dumps(blind.study_score.explain(inputs[2], report, args.task), indent=2)
            if args.task
            else digest
        )
        return
    roots = {p.name.removesuffix(".git"): p for p in args.roots or []}
    if len(roots) != len(args.roots or []) or {
        t["repo"] for t in inputs[0]["tickets"].values()
    } != set(roots):
        parser.error("provide the six distinct local Git paths")
    if args.command == "calibrate":
        blind.check_history(inputs[-1], roots, execute=True)
        return
    if args.command == "grade" and path.exists():
        parser.error("use regrade to check an existing report")
    recorded = None if args.command == "grade" else blind.read(path)
    with archived_format():
        report = asyncio.run(
            blind.score(
                *inputs,
                roots,
                recorded if args.command == "replay" else None,
                execute=args.execute,
                cache=args.cache,
            )
        )
    if recorded is None:
        save_new(path, report)
    else:
        blind.same(report, recorded)
    print(blind.verify(*inputs, report))


if __name__ == "__main__":
    main()
