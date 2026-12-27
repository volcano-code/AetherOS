#!/usr/bin/env python3
"""Check the archived development report, reconstruct it, or explicitly grade a complete seal."""

import argparse
import asyncio
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import study_protocol as protocol, study_score as scores  # noqa: E402
from aetheros.history.admission import save_new  # noqa: E402
from aetheros.history.twenty import load  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["grade", "verify", "replay", "regrade"])
    parser.add_argument("--roots", nargs="+", type=Path)
    args = parser.parse_args()
    root = protocol.EV
    inputs = [load(root / name) for name in ("public.json", "plan.json", "frozen.json")]
    path = root / "report.json"
    if args.command == "verify":
        print(scores.dev_verification(*inputs, load(path)))
        return
    if not args.roots:
        parser.error("authorized snapshot roots required")
    roots = {p.name.removesuffix(".git"): p for p in args.roots}
    old = load(path) if args.command != "grade" else None
    if old is None and path.exists():
        parser.error("use regrade to compare with the existing report")
    report = asyncio.run(
        scores.development(*inputs, roots, old if args.command == "replay" else None)
    )
    if old is None:
        save_new(path, report)
    else:
        scores.same(report, old)
    print(scores.dev_verification(*inputs, report))


if __name__ == "__main__":
    main()
