"""Audit R4-18 or start a separate offline comparison from verified local manifests."""

import argparse
import asyncio
from dataclasses import asdict
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import eighteen as trial, eighteen_score as scoring
from aetheros.history.admission import require, save_new
from aetheros.history.snapshot import digest
from aetheros.workbench import local_deployment

PINS = {
    "plan": "da7c30831a7d1877d6a4ec598aa50e8e8a5f7c60f27f666f2216da595027d8c8",
    "frozen": "2d2bbf473e90d638830a1cf7bbade5481d77dd1ac340590acfcda41168b4b563",
    "report": "9eddf5b1934412e16d56636c2a6bf5db61cf7674d99166215fc5b44695014c4a",
    "models": "d32958dc5f527940a54873d2ba4bbabfa7d7162d7820299b291e900ce8d12392",
}


def load(name):
    data = (trial.EV / (name + ".json")).read_bytes()
    require(digest(data) == PINS[name], "changed artifact " + name)
    return json.loads(data)


def validate_artifacts():
    plan, models, frozen, report = [load(n) for n in ("plan", "models", "frozen", "report")]
    trial.validate(plan)
    require(
        frozen["plan"] == trial.fingerprint(plan) and report["seal"] == trial.fingerprint(frozen),
        "incorrect seal",
    )
    require(
        models["q8"] == frozen["profile"] == asdict(trial.MODEL)
        and models["coder"]["status"] == "not_run",
        "model drift",
    )
    require(list(report["grades"]) == list(frozen["records"]) == list(trial.CASES), "case order")
    require(report["summary"] == scoring.summarize(report["grades"], frozen), "summary drift")
    return plan, frozen, report


def profiles(path):
    require(path is not None, "compare requires an offline Coder deployment receipt")
    coder, root = local_deployment.load(path)
    require(
        coder.arm == "coder" and coder.pin != trial.MODEL.pin, "expected independent Qwen Coder"
    )
    trial.linked.transport(trial.MODEL)._mounts(trial.MODEL.arm)
    return [(trial.MODEL, None), (coder, root)]


async def run_batch(roots, plan, output, models):
    require(output is not None and not output.exists(), "choose a new output directory")
    require(trial.admit(roots) == plan, "controls changed")
    output.mkdir()
    save_new(output / "plan.json", plan)
    save_new(output / "models.json", [asdict(p) for p, _ in models])
    frozen = []
    for model, root in models:
        batch = await trial.run(roots, plan, output / (model.arm + "_ledger"), model, root)
        save_new(output / (model.arm + "_frozen.json"), batch)
        frozen.append(batch)
    # Never consult held-out results before both model sessions have been sealed.
    reports = []
    for (model, _), batch in zip(models, frozen, strict=True):
        report = await scoring.score(roots, plan, batch, profile=model)
        save_new(output / (model.arm + "_report.json"), report)
        reports.append(report)
    if len(models) == 2:
        paired = scoring.compare(*frozen, *reports)
        save_new(output / "comparison.json", paired)
        return paired
    return reports[0]["summary"]


async def audit_comparison(roots, plan, folder):
    def read(name):
        return json.loads((folder / (name + ".json")).read_bytes())

    require(read("plan") == plan, "comparison plan drift")
    profiles = [trial.agent.models.Profile(**row) for row in read("models")]
    require(
        len(profiles) == 2 and profiles[0] == trial.MODEL and profiles[1].arm == "coder",
        "wrong pair",
    )
    batches = [read(p.arm + "_frozen") for p in profiles]
    reports = [
        await scoring.score(roots, plan, b, read(p.arm + "_report"), execute=True, profile=p)
        for p, b in zip(profiles, batches, strict=True)
    ]
    paired = scoring.compare(*batches, *reports)
    require(paired == read("comparison"), "unconfirmed pairing")
    return paired


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode", choices=["check", "replay", "verify", "reproduce", "compare", "verify-pair"]
    )
    parser.add_argument("repositories", type=Path, nargs="*")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--coder-profile", type=Path)
    args = parser.parse_args()
    plan, frozen, report = validate_artifacts()
    roots = {p.name.removesuffix(".git"): p for p in args.repositories}
    if args.mode != "check":
        require(
            set(roots) == {t["repo"] for t in trial.tasks()}, "provide all four local Git roots"
        )
    if args.mode in ("reproduce", "compare"):
        models = profiles(args.coder_profile) if args.mode == "compare" else [(trial.MODEL, None)]
        print(json.dumps(await run_batch(roots, plan, args.output, models)))
        return
    if args.mode == "verify-pair":
        require(args.output and args.output.is_dir(), "provide a completed comparison directory")
        print(json.dumps(await audit_comparison(roots, plan, args.output)))
        return
    if args.mode != "check":
        report = await scoring.score(roots, plan, frozen, report, execute=args.mode == "verify")
    print(json.dumps(report["summary"], ensure_ascii=False))
    print("Coder: not run (weights unavailable during original evaluation)")
    for k, g in report["grades"].items():
        print(
            k,
            *(g["arms"][a]["status"] for a in ("pure", "rules", "agent")),
            g["arms"]["agent"]["origin"] or "-",
        )


if __name__ == "__main__":
    asyncio.run(main())
