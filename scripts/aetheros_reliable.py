#!/usr/bin/env python3
"""R5-02. Separate registrations, offline generation, post-seal grading and replay."""

import argparse
import asyncio
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aetheros.history import reliable_study as study  # noqa: E402
from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command", choices=("freeze", "register", "generate", "grade", "verify", "replay")
    )
    parser.add_argument("--scope", choices=("dev", "blind"), default="blind")
    parser.add_argument(
        "--roots", type=Path, nargs="+", help="local checkouts named by repository or NAME.git"
    )
    parser.add_argument("--output", type=Path, help="private generation directory")
    parser.add_argument(
        "--execute",
        action="store_true",
        help="rerun isolated parent, reference, mutant and candidate probes",
    )
    parser.add_argument(
        "--cache", type=Path, help="recompute BGE-M3 scores using a private local cache"
    )
    parser.add_argument(
        "--prior-roots",
        nargs=8,
        type=Path,
        help="also rebuild the exclusion set from eight older local histories",
    )
    args = parser.parse_args()
    if args.prior_roots and (args.command != "replay" or args.scope != "blind"):
        parser.error("--prior-roots is a post-seal blind replay check")
    if (args.execute or args.cache) and args.command != "replay":
        parser.error("only replay accepts --execute and --cache")
    if args.command == "freeze":
        return save_new(study.EV / "policy.json", study.policy())
    scope = args.scope
    path = study.EV / scope
    data = study.base.inputs()[0] if scope == "dev" else study.read(path / "public.json")
    if args.command == "register":
        same(study.policy(), study.read(study.EV / "policy.json"))
        path.mkdir(exist_ok=True)
        return save_new(path / "plan.json", study.register(data, scope))
    plan = study.read(path / "plan.json")
    require(scope == plan["scope"], "mixed populations")
    roots = {p.name.removesuffix(".git"): p for p in args.roots or []}
    if args.command != "verify":
        require(
            len(roots) == len(args.roots or [])
            and {t["repo"] for t in data["tickets"].values()} <= set(roots),
            "missing or ambiguous local checkouts",
        )
    if args.command == "generate":
        if not args.output:
            parser.error("select --output for generation")
        return asyncio.run(study.generate(data, plan, roots, args.output))

    # Grading code and hidden cases are absent from the model path.
    from aetheros.history import reliable_score as score

    batch = study.read(path / "frozen.json")
    score.verify_generation(data, plan, batch)
    programs = None
    if args.command != "verify":
        programs = asyncio.run(
            score.replay(data, plan, batch, roots, execute=args.execute, cache=args.cache)
        )
    answer = study.read((study.base.BASE if scope == "dev" else path) / "controls.json")
    score.controls(data, plan, answer)
    if programs is not None:
        if scope == "blind":
            legacy = {p.name.removesuffix(".git"): p for p in args.prior_roots or []}
            score.history(answer, roots, legacy, args.execute)
        else:
            score.blind_score.check_history(answer, roots, args.execute)
    output = path / "report.json"
    prior = study.read(output) if args.command != "grade" else None
    hidden = (
        score.hidden(programs, answer, batch)
        if prior is None or args.execute
        else prior["observations"]
    )
    report = score.summarize(data, plan, batch, answer, hidden)
    if prior is None:
        save_new(output, report)
    else:
        same(report, prior)
    for name, row in report["totals"].items():
        print(
            scope,
            name,
            "requests",
            row["requests"],
            "executions",
            row["executions"],
            "public",
            row["public"],
            "independent",
            row["independent"],
            "of",
            row["tasks"],
        )
    print(study.fingerprint(report))


if __name__ == "__main__":
    main()
