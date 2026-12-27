#!/usr/bin/env python3
"""Check the archived development report, reconstruct it, or explicitly grade a complete seal."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import study_protocol as protocol, study_score as scores  # noqa: E402
from aetheros.history.admission import save_new  # noqa: E402
from aetheros.history.twenty import load  # noqa: E402
from scripts._r4_receipts import archived_format, replay_options  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["grade", "verify", "replay", "regrade"])
    parser.add_argument("--roots", nargs="+", type=Path)
    parser.add_argument("--task", help="explain a verified public decision, e.g. E01")
    args = replay_options(parser)
    if args.task and args.command != "verify":
        parser.error("--task requires verify")
    root = protocol.EV
    inputs = [load(root / name) for name in ("public.json", "plan.json", "frozen.json")]
    path = root / "report.json"
    if args.command == "verify":
        report = load(path)
        digest = scores.dev_verification(*inputs, report)
        if args.task and args.task not in report["registered"]:
            parser.error("unknown task")
        print(
            json.dumps(scores.explain(inputs[-1], report, args.task), indent=2)
            if args.task
            else digest
        )
        return
    if not args.roots:
        parser.error("authorized snapshot roots required")
    roots = {p.name.removesuffix(".git"): p for p in args.roots}
    if len(roots) != len(args.roots) or not {
        t["repo"] for t in inputs[0]["tickets"].values()
    } <= set(roots):
        parser.error("provide distinct local paths for every parent repository")
    old = load(path) if args.command != "grade" else None
    if old is None and path.exists():
        parser.error("use regrade to compare with the existing report")
    with archived_format():
        report = asyncio.run(
            scores.development(
                *inputs,
                roots,
                old if args.command == "replay" else None,
                execute=args.execute,
                cache=args.cache,
            )
        )
    if old is None:
        save_new(path, report)
    else:
        scores.same(report, old)
    print(scores.dev_verification(*inputs, report))


if __name__ == "__main__":
    main()
