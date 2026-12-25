"""Check R4-17 artifacts, replay receipts, verify executions or reproduce locally."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import (
    seventeen as trial,
    seventeen_extra as extra,
    seventeen_score as scoring,
)
from aetheros.history.admission import require, save_new
from aetheros.history.snapshot import digest

PINS = {
    "plan": "1f3a61dc43047d608112071425454d4b6a70b78c8a0da228be22248148e6bfa3",
    "frozen": "704d405417f89342a69b02491c7793b2888732d86f800acabdf6951dfe46f56f",
    "report": "4e5cb99449fcb5f17fc5a8c33a2aafe55a58a08b9107664eccaf72e2e1b957dc",
    "extra_plan": "dad1a29fb5017306d31197ac7757488f87e6d0d4cdf03ce1b916e813fff3fbf7",
    "extra_frozen": "0e1e0583921c735035963860e67470a3d61564d77427aa5eeff4f59a91f559f9",
    "extra_report": "bb2c13a042b1a5c6bf9282d10878704d92772b1f33109449d4cfea321f1ae181",
    "unseen": "960e9f1a40e0371947acd59c944a4f6b112edc618f2a8b65cd660da44c68448f",
}


def load(name):
    raw = (trial.EV / (name + ".json")).read_bytes()
    require(digest(raw) == PINS[name], "changed artifact " + name)
    return json.loads(raw)


def check(cohort, prefix):
    plan, frozen, report = [load(prefix + k) for k in ("plan", "frozen", "report")]
    cohort.validate(plan)
    require(
        frozen["plan"] == trial.fingerprint(plan) and report["seal"] == trial.fingerprint(frozen),
        "incorrect seal",
    )
    require(report["summary"] == scoring.summarize(report["grades"], frozen), "summary drift")
    require(list(report["grades"]) == list(frozen["records"]) == list(cohort.CASES), "task drift")
    return plan, frozen, report


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["check", "replay", "verify", "reproduce"])
    parser.add_argument("repositories", type=Path, nargs="*")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    cohorts = [(trial, ""), (extra, "extra_")]
    batches = [check(c, p) for c, p in cohorts]
    roots = {p.name.removesuffix(".git"): p for p in args.repositories}
    if args.mode != "check":
        require(
            set(roots) == {t["repo"] for t in trial.tasks() + extra.tasks()},
            "provide the three local Git roots",
        )
    fresh = args.mode == "reproduce"
    out = args.output
    if fresh:
        require(out and not out.exists(), "use a new output directory")
        out.mkdir()
        for i, (cohort, prefix) in enumerate(cohorts):
            plan = cohort.admit(roots)
            require(plan == batches[i][0], "control drift")
            save_new(out / (prefix + "plan.json"), plan)
            frozen = await cohort.run(roots, plan, out / (prefix + "ledger"))
            save_new(out / (prefix + "frozen.json"), frozen)
            batches[i] = (plan, frozen, None)
    reports = []
    for (cohort, prefix), (plan, frozen, report) in zip(cohorts, batches, strict=True):
        if args.mode != "check":
            report = await scoring.score(
                roots, plan, frozen, report, execute=args.mode == "verify", cohort=cohort
            )
            if fresh:
                save_new(out / (prefix + "report.json"), report)
        reports.append(report)
    combined = scoring.unseen(*reports, batches[0][1], batches[1][1])
    if fresh:
        save_new(out / "unseen.json", combined)
    else:
        require(combined == load("unseen"), "deduplicated summary drift")
    print(json.dumps(combined, ensure_ascii=False))
    print("case  split  pure  BGE+rules  agent  origin")
    for report in reports:
        for k, row in report["grades"].items():
            arms = row["arms"]
            print(
                k,
                "new" if k in combined["included"] else "prior",
                *(arms[a]["status"] for a in ("pure", "rules", "agent")),
                arms["agent"]["origin"] or "-",
            )


if __name__ == "__main__":
    asyncio.run(main())
