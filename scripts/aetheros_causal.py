#!/usr/bin/env python3
"""R5-03. Offline paired regression, receipt verification and post-seal checks."""

import argparse
import asyncio
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aetheros.history import causal_study as study  # noqa: E402
from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402


def check(scope, command, roots, execute):
    from aetheros.history import causal_score as score, causal_native as native

    data, plan, hits = study.inputs(scope)
    path = study.EV / scope
    batch = study.read(path / "frozen.json")
    score.verify(data, plan, hits, batch)
    if command != "verify":
        programs, modules = asyncio.run(
            score.replay(data, plan, hits, batch, roots, execute=execute)
        )
    # No candidate selection after this point.
    archive = study.prior.EV / study.POPULATIONS[scope]
    answer = study.read(archive / "controls.json")
    old, _ = score.archive(scope)
    score.prior.controls(data, dict(scope="blind"), answer)
    if command != "verify":
        score.prior.blind_score.check_history(answer, roots, execute)
    output = path / "report.json"
    saved = study.read(output) if command != "grade" else None
    observed = (
        score.prior.hidden(programs, answer, old)
        if command == "grade" or execute
        else saved["observations"]
    )
    report = score.summarize(data, plan, hits, batch, answer, observed)
    if command == "grade":
        save_new(output, report)
    else:
        same(report, saved)
        dest = path / "native.json"
        saved = study.read(dest) if command != "native" else None
        results = (
            native.run(roots, answer, batch, modules)
            if command == "native" or execute
            else saved["results"]
        )
        outcome = native.recount(batch, results)
        if command == "native":
            save_new(dest, outcome)
        else:
            same(outcome, saved)
        print(scope, "upstream", outcome["totals"])
    for name, m in report["totals"].items():
        print(
            scope,
            name,
            "diagnostics",
            m["diagnostics"]["requests"],
            "edits",
            m["edits"],
            "runs",
            m["executions"],
            "public",
            m["public"],
            "hidden",
            m["passed"],
            "of",
            m["tasks"],
        )
    print(study.fingerprint(report))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command", choices=("freeze", "generate", "grade", "native", "verify", "replay")
    )
    parser.add_argument(
        "--scope", choices=study.POPULATIONS, help="default both, in registered order"
    )
    parser.add_argument("--roots", type=Path, nargs="+", help="local repositories named NAME.git")
    parser.add_argument("--output", type=Path, help="private directory for generation checkpoints")
    parser.add_argument(
        "--execute",
        action="store_true",
        help="replay all isolated public, control, hidden and upstream probes",
    )
    args = parser.parse_args()
    if args.execute and args.command != "replay":
        parser.error("--execute requires replay")
    if args.command == "freeze":
        if args.scope:
            parser.error("the registration covers both populations")
        return study.freeze()
    scopes = [args.scope] if args.scope else list(study.POPULATIONS)
    roots = {p.name.removesuffix(".git"): p for p in args.roots or []}
    if args.command != "verify":
        for scope in scopes:
            require(
                len(roots) == len(args.roots or [])
                and {t["repo"] for t in study.public(scope)["tickets"].values()} <= set(roots),
                "missing or ambiguous local checkout",
            )
    if args.command == "generate":
        if not args.output:
            parser.error("a private --output is required")
        for scope in scopes:
            asyncio.run(study.generate(scope, roots, args.output / scope))
        return
    # Check completeness of both batches before opening either reference file.
    from aetheros.history import causal_score as score

    for scope in study.POPULATIONS:
        score.verify(*study.inputs(scope), study.read(study.EV / scope / "frozen.json"))
    for scope in scopes:
        check(scope, args.command, roots, args.execute)


if __name__ == "__main__":
    main()
