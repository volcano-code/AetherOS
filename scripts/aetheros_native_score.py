#!/usr/bin/env python3
"""Check the registered browser workflows. Replay additionally verifies the local Git content."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import native_score as score  # noqa: E402
from aetheros.history.admission import save_new  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("report", "verify", "replay"))
    parser.add_argument("--roots", nargs="+", type=Path)
    args = parser.parse_args()
    roots = {p.name.removesuffix(".git"): p for p in args.roots or []}
    if args.command == "replay":
        expected = {t["name"] for t in score.registration()["tickets"].values()}
        if len(roots) != len(args.roots or []) or set(roots) != expected:
            parser.error("supply the three distinct local repository paths")
    elif roots:
        parser.error("use replay with --roots")
    result = score.recount(roots)
    path = score.EV / "native-report.json"
    if args.command == "report":
        save_new(path, result)
    else:
        score.same(result, score.load(path))
    print(json.dumps(result["metrics"]))


if __name__ == "__main__":
    main()
