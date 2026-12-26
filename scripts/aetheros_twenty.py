"""R4-20 offline comparison. Generation, sealed grading and model-free verification are separate."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aetheros.history import eighteen_score, twenty, twenty_score
from aetheros.history.admission import require, save_new
from aetheros.history.admit_runner import fingerprint
from aetheros.history.fourteen_score import same


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["register", "run", "score", "check", "replay", "verify"])
    parser.add_argument("repositories", nargs="*", type=Path)
    parser.add_argument("--scope", choices=["primary", "diagnostic"], default="primary")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--folder", type=Path, default=twenty.EV)
    args = parser.parse_args()
    old = twenty.legacy()
    if args.mode == "register":
        require(args.output, "choose a new registration file")
        registration = twenty.register(old)
        save_new(args.output, registration)
        return dict(registration=fingerprint(registration))
    plan = twenty.load(twenty.EV / "plan.json")
    twenty.validate(plan, old)
    roots = {p.name.removesuffix(".git"): p for p in args.repositories}
    if args.mode != "check":
        require(
            len(roots) == len(args.repositories) == 4
            and set(roots) == {t["repo"] for t in twenty.base.tasks()},
            "provide the four pinned local Git roots",
        )
    if args.mode == "run":
        require(args.output and not args.output.exists(), "choose a new batch directory")
        if args.scope == "diagnostic":
            # The given-target diagnosis cannot silently replace or precede the primary run.
            primary = twenty.load(args.folder / "primary" / "frozen.json")
            report = twenty.load(args.folder / "primary" / "report.json")
            same(report, twenty_score.summarize(old, plan, primary, report["grades"], "primary"))
        return dict(seal=await twenty.run(roots, old, plan, args.scope, args.output))
    if args.mode == "score":
        folder = args.folder / args.scope
        output = folder / "report.json"
        require(not output.exists(), "existing grades")
        data = twenty.load(folder / "frozen.json")
        result = await twenty_score.score(roots, old, plan, data, args.scope)
        save_new(output, result)
        return result["metrics"]
    execute = args.mode == "verify"
    if args.mode != "check":
        await eighteen_score.score(roots, old.plan, old.frozen, old.report, execute=execute)
    metrics = {}
    for scope in ("primary", "diagnostic"):
        data = twenty.load(args.folder / scope / "frozen.json")
        recorded = twenty.load(args.folder / scope / "report.json")
        same(recorded, twenty_score.summarize(old, plan, data, recorded["grades"], scope))
        if args.mode != "check":
            await twenty_score.score(roots, old, plan, data, scope, recorded, execute)
        metrics[scope] = recorded["metrics"]
    return metrics


if __name__ == "__main__":
    print(json.dumps(asyncio.run(main()), ensure_ascii=False))
