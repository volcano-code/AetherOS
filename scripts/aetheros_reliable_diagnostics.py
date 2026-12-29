#!/usr/bin/env python3
"""Inspect the three unresolved native receipts separately. Does not change any grade."""

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import reliable_diagnostics as extra  # noqa: E402
from aetheros.history.admission import save_new  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("run", "verify", "replay"))
    parser.add_argument("--roots", type=Path, nargs="+")
    args = parser.parse_args()
    roots = {p.name.removesuffix(".git"): p for p in args.roots or []}
    if len(roots) != len(args.roots or []) or bool(roots) != (args.command != "verify"):
        parser.error("run and replay require unique local repositories, verify uses only receipts")
    if args.command == "run" and extra.OUTPUT.exists():
        parser.error("receipts already exist, use replay")
    result = extra.audit(roots or None)
    if args.command == "run":
        save_new(extra.OUTPUT, result)
    elif args.command == "replay":
        same(result, extra.read(extra.OUTPUT))
    for label, counts in result["failures"].items():
        print(label, "failures", counts)


if __name__ == "__main__":
    main()
