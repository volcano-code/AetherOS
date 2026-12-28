#!/usr/bin/env python3
"""Audit R5-01. Generation and grading run in separate processes."""

import argparse
import ast
import asyncio
from contextlib import contextmanager
from functools import partial
import json
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import atomic_score as score  # noqa: E402
from aetheros.history.admission import save_new  # noqa: E402
from aetheros.workbench import recovery_agent  # noqa: E402


@contextmanager
def archived_format():
    # The sealed syntax digests use Python 3.12's rendering of empty AST fields.
    original = recovery_agent.ast
    try:
        if sys.version_info >= (3, 13):
            recovery_agent.ast = SimpleNamespace(
                parse=ast.parse, dump=partial(ast.dump, show_empty=True)
            )
        yield
    finally:
        recovery_agent.ast = original


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("verify", "reference", "grade", "replay"))
    parser.add_argument("--roots", nargs=6, type=Path)
    parser.add_argument(
        "--execute",
        action="store_true",
        help="re-execute both public and independent tests during replay",
    )
    parser.add_argument(
        "--focus", action="store_true", help="verify the separate single-expression study"
    )
    args = parser.parse_args()
    experiment = score.focus_study if args.focus else score.study
    if args.execute and args.command != "replay":
        parser.error("--execute is only available for replay")
    roots = {p.name.removesuffix(".git"): p for p in args.roots or []}
    if args.command != "verify" and len(roots) != 6:
        parser.error("six distinct local Git repositories required")
    ref = score.EV / "reference.json"
    if args.command in ("reference", "replay"):
        reference = score.reference(roots)
        if args.command == "reference" and not ref.exists():
            save_new(ref, reference)
        else:
            score.same(score.read(ref), reference)
            score.check_reference(reference)
        if args.command == "reference":
            print(reference["accepted"], score.fingerprint(reference))
            return
    batch = score.read(experiment.EV / "frozen.json")
    path = experiment.EV / "report.json"
    if args.command == "grade" and path.exists():
        parser.error("report exists, use replay --execute")
    report = None if args.command == "grade" else score.read(path)
    if args.command != "verify":
        with archived_format():
            actual = asyncio.run(
                score.grade(batch, roots, report, execute=args.execute, experiment=experiment)
            )
        if report is None:
            save_new(path, actual)
            print(score.fingerprint(actual), actual["totals"])
            return
    print(json.dumps(score.verify(batch, report, experiment), sort_keys=True))


if __name__ == "__main__":
    main()
