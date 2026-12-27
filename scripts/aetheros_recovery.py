#!/usr/bin/env python3
"""Check seven archived public failures. Optional local parents enable full reconstruction."""

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import recovery_cases as history  # noqa: E402
from scripts._r4_receipts import archived_format  # noqa: E402


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--roots", nargs="+", type=Path, help="local Git directories named by repository"
    )
    cli.add_argument(
        "--execute", action="store_true", help="run the authorized offline containers again"
    )
    args = cli.parse_args()
    roots = {path.name.removesuffix(".git"): path for path in args.roots or []}
    if len(roots) != len(args.roots or []) or args.execute and not roots:
        cli.error("provide distinct repository roots for execution")
    with archived_format():
        receipt = history.verify(history.published(), roots, args.execute)
    print("executed" if args.execute else "reconstructed" if roots else "archived", receipt)


if __name__ == "__main__":
    main()
