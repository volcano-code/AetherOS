"""Verify published R4-15 receipts or reproduce in a new directory using offline assets."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import fifteen as trial, fifteen_score
from aetheros.history.admission import require, save_new
from aetheros.history.snapshot import digest

PINS = {
    "frozen": "87eee8765996a54dcbe3f6e6f64de064819b652f3abb12a6302ff53971aa1b86",
    "plan": "03137c8367ed5dca74a7a4f1a3521d1de9d3c80f9e1e845be3deff17eec97357",
    "report": "b9e2a81ed3348cd4bb340cde805c7944c8586c3816e12b8a9dbea1dbf82a01c9",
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
    require(report["summary"] == fifteen_score.summarize(report["grades"], frozen), "summary drift")
    if args.mode != "check":
        roots = {p.name.removesuffix(".git"): p for p in args.repositories}
        require(
            set(roots) == {t["repo"] for t in trial.tasks()}, "provide the three local Git roots"
        )
        if args.mode == "reproduce":
            out = args.output
            require(out and not out.exists(), "use a new output directory")
            out.mkdir()
            fresh = trial.admit(roots)
            require(fresh == plan, "control drift")
            save_new(out / "plan.json", fresh)
            run = await trial.run(roots, plan, out / "ledger")
            save_new(out / "frozen.json", run)
            report = await fifteen_score.score(roots, plan, run)
            save_new(out / "report.json", report)
        else:
            await fifteen_score.score(roots, plan, frozen, report, execute=args.mode == "verify")
    print(json.dumps(report["summary"], ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
