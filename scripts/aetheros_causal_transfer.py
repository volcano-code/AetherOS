#!/usr/bin/env python3
"""Freeze and verify the additional diagnostic budget on disjoint panel C."""

import argparse
import asyncio
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import causal_native, causal_transfer as study  # noqa: E402
from aetheros.history.admission import require, save_new  # noqa:E402
from aetheros.history.fourteen_score import same  # noqa:E402


def audit(args, data, plan, roots):
    ev = study.EV
    batch = study.read(ev / "frozen.json")
    expanded = study.validate(data, plan, batch)
    grading = args.command == "grade"
    if args.command != "verify":
        programs, files = asyncio.run(
            study.replay(data, plan, batch, roots, execute=args.execute, cache=args.vectors)
        )
    # No test, held input or reference commit is consumed until the entire
    # batch, including both extensions, is sealed and verified.
    answer = study.read(args.answers if grading else ev / "controls.json")
    study.controls(data, plan, answer)
    scorer = study.score.first.prior
    if args.command != "verify":
        previous = {p.name: p for p in args.legacy or []}
        require(previous or not (grading or args.execute), "need local legacy worktrees")
        scorer.history(answer, roots, previous, execute=args.execute)
    stored = None if grading else study.read(ev / "report.json")
    observed = (
        scorer.hidden(programs, answer, expanded)
        if grading or args.execute
        else stored["observations"]
    )
    report = study.summarize(data, plan, batch, answer, observed)
    if grading:
        save_new(ev / "controls.json", answer)
        save_new(ev / "report.json", report)
    else:
        same(stored, report)
        writing = args.command == "native"
        saved = None if writing else study.read(ev / "native.json")
        probes = (
            causal_native.run(roots, answer, expanded, files)
            if writing or args.execute
            else saved["results"]
        )
        native = causal_native.native.recount(expanded, probes, arms=study.MODES)
        if writing:
            save_new(ev / "native.json", native)
        else:
            same(saved, native)
        print("upstream", native["totals"])
    print("located", sum(r["located"] for r in report["tasks"].values()))
    for name, result in report["totals"].items():
        print(
            name,
            {
                k: result[k]
                for k in ("passed", "public", "executions", "edits", "corrected_hidden", "origins")
            },
        )
    print("local usage", report["physical"], "additional", report["additional"])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("freeze", "register", "verify"):
        sub.add_parser(name)
    for name in ("generate", "grade", "native", "replay"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--roots", type=Path, nargs="+", required=True)
        if name == "generate":
            cmd.add_argument("--output", type=Path, required=True)
        if name == "grade":
            cmd.add_argument("--answers", type=Path, required=True)
        if name in ("grade", "replay"):
            cmd.add_argument("--legacy", type=Path, nargs="+", required=name == "grade")
        if name == "replay":
            cmd.add_argument("--execute", action="store_true")
            cmd.add_argument("--vectors", type=Path)
    p.set_defaults(roots=[], legacy=None, execute=False, vectors=None)
    args = p.parse_args()
    if args.command == "freeze":
        return save_new(study.EV / "policy.json", study.policy())
    if args.command == "register":
        same(study.policy(), study.read(study.EV / "policy.json"))
        return save_new(
            study.EV / "plan.json", study.register(study.read(study.EV / "public.json"))
        )
    if args.execute and not args.legacy:
        p.error("--execute requires --legacy")
    data, plan = study.inputs()
    roots = {p.stem: p for p in args.roots}
    if args.command != "verify":
        require(
            len(roots) == len(args.roots)
            and {t["repo"] for t in data["tickets"].values()} <= set(roots),
            "incomplete local histories",
        )
    if args.command == "generate":
        return asyncio.run(study.generate(data, plan, roots, args.output))
    audit(args, data, plan, roots)


if __name__ == "__main__":
    main()
