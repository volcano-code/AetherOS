#!/usr/bin/env python3
"""Run the expression repair comparison, or verify its evidence without a model."""

import argparse
import asyncio
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import causal_search_study as study, causal_native  # noqa: E402
from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402


def audit(args, data, plan, roots):
    ev = study.EV
    batch = study.read(ev / "frozen.json")
    study.validate(data, plan, batch)
    op = args.command
    if op != "verify":
        programs, files = asyncio.run(
            study.replay(data, plan, batch, roots, execute=args.execute, cache=args.vectors)
        )
    # Only sealed answers can reach this point.
    answer = study.read(args.answers if op == "grade" else ev / "controls.json")
    study.controls(data, plan, answer)
    score = study.score.first.prior
    if op != "verify":
        previous = {p.name: p for p in args.legacy or []}
        if op == "grade" or args.execute:
            require(previous, "need local legacy worktrees")
        score.history(answer, roots, previous, execute=args.execute)
    target = ev / "report.json"
    stored = None if op == "grade" else study.read(target)
    outcomes = (
        score.hidden(programs, answer, batch)
        if op == "grade" or args.execute
        else stored["observations"]
    )
    report = study.summarize(data, plan, batch, answer, outcomes)
    if op == "grade":
        save_new(ev / "controls.json", answer)
        save_new(target, report)
    else:
        same(report, stored)
        native = ev / "native.json"
        receipt = None if op == "native" else study.read(native)
        probes = (
            causal_native.run(roots, answer, batch, files)
            if op == "native" or args.execute
            else receipt["results"]
        )
        result = causal_native.native.recount(batch, probes, arms=study.MODES)
        if op == "native":
            save_new(native, result)
        else:
            same(result, receipt)
        print("upstream", result["totals"])
    print("located", sum(r["located"] for r in report["tasks"].values()))
    for name, m in report["totals"].items():
        print(
            name,
            "passed",
            m["passed"],
            "of",
            m["tasks"],
            "public",
            m["public"],
            "runs",
            m["executions"],
            "/",
            m["edits"],
            "corrected",
            m["corrected_hidden"],
            m["origins"],
        )
    print("physical", report["physical"], study.fingerprint(report))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parsers = parser.add_subparsers(dest="command", required=True)
    for op in ("freeze", "register", "verify"):
        parsers.add_parser(op)
    for op in ("generate", "grade", "native", "replay"):
        child = parsers.add_parser(op)
        child.add_argument(
            "--roots",
            type=Path,
            nargs="+",
            required=True,
            help="local upstream histories named NAME.git",
        )
        if op == "generate":
            child.add_argument("--output", type=Path, required=True)
        if op == "grade":
            child.add_argument("--answers", type=Path, required=True)
        if op in ("grade", "replay"):
            child.add_argument("--legacy", type=Path, nargs="+", required=op == "grade")
        if op == "replay":
            child.add_argument("--vectors", type=Path)
            child.add_argument("--execute", action="store_true")
    parser.set_defaults(legacy=None, execute=False, vectors=None, roots=[])
    args = parser.parse_args()
    if args.command == "freeze":
        return save_new(study.EV / "policy.json", study.policy())
    if args.command == "register":
        same(study.policy(), study.read(study.EV / "policy.json"))
        return save_new(
            study.EV / "plan.json", study.register(study.read(study.EV / "public.json"))
        )
    if args.execute and not args.legacy:
        parser.error("--execute requires --legacy to check earlier exclusions")
    data, plan = study.inputs()
    roots = {p.name.removesuffix(".git"): p for p in args.roots}
    if args.command != "verify":
        require(
            len(roots) == len(args.roots)
            and {t["repo"] for t in data["tickets"].values()} <= set(roots),
            "incomplete or ambiguous local histories",
        )
    if args.command == "generate":
        return asyncio.run(study.generate(data, plan, roots, args.output))
    audit(args, data, plan, roots)


if __name__ == "__main__":
    main()
