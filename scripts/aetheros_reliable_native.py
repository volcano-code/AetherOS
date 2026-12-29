#!/usr/bin/env python3
"""Verify stored upstream-test results, or rerun immutable repository snapshots locally."""

import argparse
import asyncio
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import reliable_native as native  # noqa: E402
from aetheros.history.admission import save_new  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("run", "replay", "verify"))
    parser.add_argument("--roots", type=Path, nargs="+")
    args = parser.parse_args()
    path = native.EV / "native.json"
    if args.command == "verify":
        if args.roots:
            parser.error("verification reads only archived results")
        batch = native.check_main()[2]
        saved = native.study.read(path)
        output = native.recount(batch, saved["results"])
        same(output, saved)
    else:
        roots = {p.name.removesuffix(".git"): p for p in args.roots or []}
        data = native.study.read(native.EV / "public.json")
        if len(roots) != len(args.roots or []) or not {
            t["repo"] for t in data["tickets"].values()
        } <= set(roots):
            parser.error("missing or ambiguous histories")
        if args.command == "run" and path.exists():
            parser.error("results already saved, use replay")
        output = asyncio.run(native.run(roots))
        if args.command == "run":
            save_new(path, output)
        else:
            same(output, native.study.read(path))
    print(output["totals"])
    print(native.fingerprint(output))


if __name__ == "__main__":
    main()
