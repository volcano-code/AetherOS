#!/usr/bin/env python3
"""Run one frozen offline protocol on authorized parent snapshots. No grader import."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import study_protocol as study  # noqa: E402
from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.history.admit_runner import fingerprint  # noqa: E402
from aetheros.history.study_ledger import Ledger  # noqa: E402
from aetheros.history.twenty import load  # noqa: E402


async def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "command",
        choices=["development", "register", "init", "status", "run", "seal", "verify", "replay"],
    )
    cli.add_argument("evidence", type=Path)
    cli.add_argument("--ledger", type=Path)
    cli.add_argument("--cache", type=Path)
    cli.add_argument("--roots", nargs="+", type=Path)
    cli.add_argument("--tasks", nargs="+")
    cli.add_argument("--execute", action="store_true", help="repeat public probes during replay")
    args = cli.parse_args()
    cmd = args.command
    out = args.evidence
    if cmd in ("development", "register"):
        out.mkdir(exist_ok=True)
        if cmd == "development":
            save_new(out / "public.json", study.development())
        plan = study.register(load(out / "public.json"))
        save_new(out / "plan.json", plan)
        print(fingerprint(plan))
        return
    data = load(out / "public.json")
    plan = load(out / "plan.json")
    study.validate(data, plan)
    roots = {p.name.removesuffix(".git"): p for p in args.roots or []}
    if cmd in ("run", "replay"):
        require(
            len(roots) == len(args.roots or [])
            and {v["repo"] for v in data["tickets"].values()} <= set(roots),
            "supply authorized local repository roots",
        )
    if cmd in ("status", "run", "init", "seal"):
        require(args.ledger, "--ledger is required")
    if cmd == "init":
        Ledger.create(args.ledger, plan)
    elif cmd == "status":
        print(json.dumps(Ledger(args.ledger, plan).status()))
    elif cmd == "run":
        await study.run(data, plan, roots, args.ledger, args.cache, args.tasks or plan["tasks"])
    else:
        if cmd == "seal":
            batch = study.seal(data, plan, args.ledger)
            save_new(out / "frozen.json", batch)
        else:
            batch = load(out / "frozen.json")
        if cmd == "replay":
            async for k, _ in study.replay(data, plan, batch, roots, args.execute, args.cache):
                print(k, "replayed", flush=True)
        print(study.validate_seal(data, plan, batch))


if __name__ == "__main__":
    asyncio.run(main())
