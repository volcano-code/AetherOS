#!/usr/bin/env python3
"""Record R5-01 model edits on the disclosed 24-ticket development set."""

import argparse
import asyncio
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import atomic_study as study  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--roots", nargs=6, required=True, type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--focus", action="store_true", help="separate one-expression study")
    args = parser.parse_args()
    roots = {r.name.removesuffix(".git"): r for r in args.roots}
    runner = study
    if args.focus:
        from aetheros.history import focus_study as runner
    asyncio.run(runner.run(args.out, roots))


if __name__ == "__main__":
    main()
