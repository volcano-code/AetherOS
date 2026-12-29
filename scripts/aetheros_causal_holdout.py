#!/usr/bin/env python3
"""Freeze, run and audit the ten-task independent R5-03.2 comparison on local history."""

import argparse
import asyncio
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aetheros.history import causal_holdout as study  # noqa: E402
from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402


def check(args, data, plan, roots):
    from aetheros.history import causal_native

    path = study.EV
    command = args.command
    batch = study.read(path / "frozen.json")
    study.validate(data, plan, batch)
    if command != "verify":
        programs, modules = asyncio.run(
            study.replay(data, plan, batch, roots, execute=args.execute, cache=args.vectors)
        )
    # Open controls only after validating every sealed position.
    answer = study.read(args.answers if command == "grade" else path / "controls.json")
    study.controls(data, plan, answer)
    prior = study.score.first.prior
    if command != "verify":
        previous = {p.name: p for p in args.legacy or []}
        if command == "grade":
            require(bool(previous), "grade requires local legacy checkouts")
        prior.history(answer, roots, previous, execute=args.execute)
    dest = path / "report.json"
    saved = None if command == "grade" else study.read(dest)
    observations = (
        prior.hidden(programs, answer, batch)
        if command == "grade" or args.execute
        else saved["observations"]
    )
    report = study.summarize(data, plan, batch, answer, observations)
    if command == "grade":
        save_new(path / "controls.json", answer)
        save_new(dest, report)
    else:
        same(report, saved)
        dest = path / "native.json"
        saved = None if command == "native" else study.read(dest)
        results = (
            causal_native.run(roots, answer, batch, modules)
            if command == "native" or args.execute
            else saved["results"]
        )
        outcome = causal_native.native.recount(batch, results, arms=study.study.MODES)
        if command == "native":
            save_new(dest, outcome)
        else:
            same(outcome, saved)
        print("upstream", outcome["totals"])
    print("located", sum(t["located"] for t in report["tasks"].values()))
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
    parser.add_argument(
        "command", choices=("freeze", "register", "generate", "grade", "native", "verify", "replay")
    )
    parser.add_argument(
        "--roots", type=Path, nargs="+", help="local upstream histories named NAME.git"
    )
    parser.add_argument("--legacy", type=Path, nargs="+", help="local historical task repositories")
    parser.add_argument("--output", type=Path, help="new private generation folder")
    parser.add_argument("--answers", type=Path, help="post-seal grading key")
    parser.add_argument("--vectors", type=Path, help="optional BGE-M3 replay cache")
    parser.add_argument(
        "--execute", action="store_true", help="re-execute all test probes on replay"
    )
    args = parser.parse_args()
    command = args.command
    if (args.execute or args.vectors) and command != "replay":
        parser.error("rerun options require replay")
    if (command == "grade") != bool(args.answers):
        parser.error("only grade requires --answers")
    if command == "freeze":
        return save_new(study.EV / "policy.json", study.policy())
    if command == "register":
        same(study.policy(), study.read(study.EV / "policy.json"))
        return save_new(
            study.EV / "plan.json", study.register(study.read(study.EV / "public.json"))
        )
    data, plan = study.inputs()
    roots = {p.name.removesuffix(".git"): p for p in args.roots or []}
    if command != "verify":
        require(
            len(roots) == len(args.roots or [])
            and {t["repo"] for t in data["tickets"].values()} <= set(roots),
            "incomplete local revisions",
        )
    if command == "generate":
        if not args.output:
            parser.error("private --output required")
        return asyncio.run(study.generate(data, plan, roots, args.output))
    check(args, data, plan, roots)


if __name__ == "__main__":
    main()
