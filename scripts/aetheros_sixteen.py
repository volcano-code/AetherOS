"""Verify published R4-16 receipts or reproduce in a new directory using offline assets."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import sixteen as trial, sixteen_score
from aetheros.history.admission import require, save_new
from aetheros.history.snapshot import digest

PINS = {
    "frozen": "1cb36ead4c918e2bf338c13d615890e97348d1c14d4c1177109166e56fec54a0",
    "plan": "12759e9e3392de94984b70728d13fd6312c04d775fac1be9c49d8cf872f41d89",
    "report": "43b1c6bb2c4146d49afb0760ae7503654fa1a5503bab5b3664063bd13af674a1",
}


def load(name):
    data = (trial.EV / (name + ".json")).read_bytes()
    require(digest(data) == PINS[name], "changed artifact " + name)
    return json.loads(data)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["check", "replay", "verify", "reproduce"])
    parser.add_argument("repositories", type=Path, nargs="*")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    plan, frozen, report = [load(n) for n in ("plan", "frozen", "report")]
    trial.validate(plan)
    require(
        frozen["plan"] == trial.fingerprint(plan) and report["seal"] == trial.fingerprint(frozen),
        "incorrect seal",
    )
    require(report["summary"] == sixteen_score.summarize(report["grades"], frozen), "summary drift")
    if args.mode != "check":
        roots = {p.name.removesuffix(".git"): p for p in args.repositories}
        require(set(roots) == {t["repo"] for t in trial.tasks()}, "provide the two local Git roots")
        if args.mode == "reproduce":
            out = args.output
            require(out and not out.exists(), "use a new output directory")
            out.mkdir()
            fresh = trial.admit(roots)
            require(fresh == plan, "control drift")
            save_new(out / "plan.json", fresh)
            run = await trial.run(roots, plan, out / "ledger")
            save_new(out / "frozen.json", run)
            report = await sixteen_score.score(roots, plan, run)
            save_new(out / "report.json", report)
        else:
            await sixteen_score.score(roots, plan, frozen, report, execute=args.mode == "verify")
    print(json.dumps(report["summary"], ensure_ascii=False))
    for key, grade in report["grades"].items():
        left = grade["arms"]["rules"]
        right = grade["arms"]["agent"]
        print(key, left["status"], right["status"], right["origin"] or "-")


if __name__ == "__main__":
    asyncio.run(main())
