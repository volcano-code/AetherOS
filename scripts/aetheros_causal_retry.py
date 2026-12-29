#!/usr/bin/env python3
"""R5-03.2. Freeze and audit paired recovery on the two R5-03 regression populations."""

import argparse
import asyncio
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aetheros.history import causal_retry_study as study  # noqa: E402
from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402


def evaluate(scope, args, roots, inputs, batch):
    from aetheros.history import causal_native, causal_retry_score as score

    data, _, _ = inputs
    path = study.EV / scope
    command = args.command
    prior = score.first.prior
    read = study.st.read
    if command != "verify":
        programs, modules = asyncio.run(score.replay(*inputs, batch, roots, execute=args.execute))
    archive = study.prior.EV / study.st.POPULATIONS[scope]
    answer = read(archive / "controls.json")
    old, _ = score.first.archive(scope)
    prior.controls(data, dict(scope="blind"), answer)
    if command != "verify":
        prior.blind_score.check_history(answer, roots, args.execute)
    dest = path / "report.json"
    saved = read(dest) if command != "grade" else None
    observed = (
        prior.hidden(programs, answer, old)
        if command == "grade" or args.execute
        else saved["observations"]
    )
    report = score.summarize(*inputs, batch, answer, observed)
    if command == "grade":
        save_new(dest, report)
    else:
        same(report, saved)
        dest = path / "native.json"
        saved = read(dest) if command != "native" else None
        results = (
            causal_native.run(roots, answer, batch, modules)
            if command == "native" or args.execute
            else saved["results"]
        )
        outcome = causal_native.native.recount(batch, results, arms=study.MODES)
        if command == "native":
            save_new(dest, outcome)
        else:
            same(outcome, saved)
        print(scope, "upstream", outcome["totals"])
    for name, m in report["totals"].items():
        print(
            scope,
            name,
            m["passed"],
            "/",
            m["tasks"],
            "public",
            m["public"],
            "runs",
            m["executions"],
            "/",
            m["edits"],
            "corrected",
            m["corrected_hidden"],
            "origins",
            m["origins"],
        )
    print(scope, "actual usage", report["physical"], study.fingerprint(report))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command", choices=("freeze", "generate", "grade", "native", "verify", "replay")
    )
    parser.add_argument("--roots", type=Path, nargs="+", help="local repositories named NAME.git")
    parser.add_argument("--output", type=Path, help="private generation directory")
    parser.add_argument(
        "--execute", action="store_true", help="rerun public, control, withheld and upstream tests"
    )
    args = parser.parse_args()
    if args.execute and args.command != "replay":
        parser.error("--execute requires replay")
    if args.command == "freeze":
        return study.freeze()
    scopes = study.st.POPULATIONS
    roots = {p.name.removesuffix(".git"): p for p in args.roots or []}
    if args.command != "verify":
        for scope in scopes:
            require(
                len(roots) == len(args.roots or [])
                and {t["repo"] for t in study.st.public(scope)["tickets"].values()} <= set(roots),
                "missing or ambiguous local checkout",
            )
    if args.command == "generate":
        if not args.output:
            parser.error("private --output required")
        for scope in scopes:
            asyncio.run(study.generate(scope, roots, args.output / scope))
        return
    # Verify both populations before opening either control set.
    from aetheros.history import causal_retry_score as score

    ready = {}
    for scope in scopes:
        inputs = study.inputs(scope)
        batch = study.st.read(study.EV / scope / "frozen.json")
        score.verify(*inputs, batch)
        ready[scope] = (inputs, batch)
    for scope in scopes:
        evaluate(scope, args, roots, *ready[scope])


if __name__ == "__main__":
    main()
