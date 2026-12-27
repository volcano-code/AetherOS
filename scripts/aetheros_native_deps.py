#!/usr/bin/env python3
"""Prepare an optional private test dependency bundle using trusted local files only."""

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.workbench.native_bundle import build  # noqa: E402


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--record",
        type=Path,
        action="append",
        required=True,
        help="local .dist-info/RECORD, one per pure-Python distribution",
    )
    cli.add_argument(
        "--catalogs", metavar="PATH::SHA", help="committed gettext translation sources"
    )
    cli.add_argument("--msgfmt", type=Path, help="absolute path to a trusted local GNU msgfmt")
    cli.add_argument(
        "--output", type=Path, required=True, help="new private file outside the project"
    )
    args = cli.parse_args()
    checksum = build(args.record, args.output, source=args.catalogs, msgfmt=args.msgfmt)
    print("sha256:" + checksum)


if __name__ == "__main__":
    main()
