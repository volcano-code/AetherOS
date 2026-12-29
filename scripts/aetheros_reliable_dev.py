#!/usr/bin/env python3
"""Recount or replay the matched portion of the interrupted development batch."""

import argparse
import asyncio
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import reliable_dev as dev  # noqa: E402
from aetheros.history.admission import save_new  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", choices=("finish", "grade", "replay", "verify"))
    cli.add_argument("--roots", nargs="+", type=Path)
    cli.add_argument("--output", type=Path)
    cli.add_argument("--execute", action="store_true")
    args = cli.parse_args()
    if args.execute and args.command != "replay":
        cli.error("use --execute only with replay")
    roots = {p.name.removesuffix(".git"): p for p in args.roots or []}
    if args.command != "verify" and (
        len(roots) != len(args.roots or [])
        or not {t["repo"] for t in dev.inputs()[0]["tickets"].values()} <= set(roots)
    ):
        cli.error("missing or ambiguous histories")
    if args.command == "finish":
        if not args.output:
            cli.error("missing original generation folder")
        return asyncio.run(dev.complete_unstarted(args.output, roots))
    batch = dev.read(dev.DEV / "partial.json")
    path = dev.DEV / "matched.json"
    prior = None if args.command == "grade" else dev.read(path)
    if args.command != "verify":
        programs = asyncio.run(dev.replay(batch, roots, args.execute))
        from aetheros.history import reliable_score as score

        answer = dev.read(dev.study.base.BASE / "controls.json")
        score.blind_score.check_history(answer, roots, args.execute)
    if prior is None or args.execute:
        observations = score.hidden(programs, answer, batch)
    else:
        observations = prior["observations"]
    result = dev.summarize(batch, observations)
    if prior is None:
        save_new(path, result)
    else:
        same(prior, result)
    print("Incomplete development batch. Unavailable", result["unavailable"])
    for name, row in result["totals"].items():
        print(
            name,
            row["executions"],
            "executions in",
            row["requests"],
            "requests",
            row["public"],
            "public",
            row["independent"],
            "independent of",
            row["tasks"],
        )
    print(dev.fingerprint(result))


if __name__ == "__main__":
    main()
