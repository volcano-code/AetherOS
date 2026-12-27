#!/usr/bin/env python3
"""Optional two-deployment experiment on disclosed development tasks only."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import model_pair as pair  # noqa:E402
from aetheros.history.admission import require, save_new  # noqa:E402


async def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", choices=["run", "grade", "verify"])
    cli.add_argument("--q8-ready", type=Path)
    cli.add_argument("--coder-ready", type=Path)
    cli.add_argument("--folder", required=True, type=Path)
    cli.add_argument("--roots", nargs="+", required=True, type=Path)
    args = cli.parse_args()
    public = pair.load(pair.protocol.EV / "public.json")
    roots = {p.name.removesuffix(".git"): p for p in args.roots}
    require(
        len(roots) == len(args.roots)
        and set(roots) == {r["repo"] for r in public["tickets"].values()},
        "wrong parent roots",
    )
    if args.command == "run":
        if not (args.q8_ready and args.coder_ready):
            cli.error("both offline deployment receipts required")
        print(await pair.run(args.folder, roots, dict(q8=args.q8_ready, coder=args.coder_ready)))
        return
    folder = args.folder
    plan = pair.load(folder / "plan.json")
    batch = pair.load(folder / "sealed.json")
    require(pair.Ledger(folder, plan).complete() == batch["records"], "different ledger")
    report = await pair.score(roots, plan, public, batch)
    if args.command == "grade":
        save_new(folder / "report.json", report)
    require(report == pair.load(folder / "report.json"), "report drift")
    print(json.dumps(report["outcomes"]))


if __name__ == "__main__":
    asyncio.run(main())
