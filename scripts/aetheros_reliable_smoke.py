#!/usr/bin/env python3
"""Check a synthetic browser run and replay its recorded patch without calling a model."""

from pathlib import Path
import argparse
import json
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history.admission import require  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402
from aetheros.workbench import acceptance, atomic_edit, native_partition  # noqa: E402
from scripts import aetheros_rule_example, aetheros_edit  # noqa: E402


SOURCE = Path(__file__).resolve().parents[1] / "docs/evidence/r5-02/workbench"


def check(summary, outcome, *, action="reliable"):
    require(action in ("reliable", "scoped"), "unexpected workbench action")
    steps = summary["steps"]
    counts = summary["counts"]
    same(
        outcome,
        dict(
            public=1,
            independent=2,
            replayed=True,
            calls=[[k, 200] for k in (action, "test", "accept", "bundle")],
        ),
    )
    require(
        summary["model"] == "q8"
        and all(type(summary[k]) is int and summary[k] > 0 for k in ("tokens", "elapsed_ms")),
        "missing local usage",
    )
    same(
        counts,
        dict(
            diagnostics=0,
            edits=len(steps),
            model_executions=sum(step["executed"] for step in steps),
            rule_executions=0,
        ),
    )
    require(
        1 <= len(steps) <= 3
        and steps[-1]["result"] == "public_pass"
        and all(type(step["executed"]) is bool for step in steps)
        and steps[-1]["executed"]
        and type(steps[-1]["failed"]) is int
        and not steps[-1]["failed"]
        and not any(r["result"] == "public_pass" for r in steps[:-1]),
        "missing or extra proposal",
    )
    return summary["patch"]


def replay(folder, patch):
    spec = aetheros_rule_example.create(folder)
    repo = aetheros_edit.Repository.open(spec)
    before = {p: p.read_bytes() for p in folder.rglob("*.py")}
    sites = aetheros_edit.select(repo, ["A=stock.py:1"])
    _, modules, actual = atomic_edit.from_diff(repo, sites, patch)
    same(actual, patch)
    plan = native_partition.plan_for(spec, repo.revision, "tests/test_stock.py", ())
    contract = acceptance.calibrate(plan, [0])
    contract.validate()
    for name, indices in (("public", [0]), ("independent", [1, 2])):
        same(contract.indices(name), indices)
        report = native_partition.run(plan, plan.parent | modules, indices)
        require(
            report["status"] == "completed"
            and not report["failed"]
            and report["selected"] == indices,
            "fixture patch regression",
        )
    require({p: p.read_bytes() for p in folder.rglob("*.py")} == before, "fixture files changed")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--execute", action="store_true", help="requires the local pytest image")
    args = cli.parse_args()
    patch = check(
        *(json.loads((SOURCE / name).read_bytes()) for name in ("summary.json", "result.json"))
    )
    # Both later UI runs yielded the exact same patch. Replay it just once.
    for action in ("reliable", "scoped"):
        evidence = json.loads((SOURCE / (action + ".json")).read_bytes())
        same(check(evidence["summary"], evidence["outcome"], action=action), patch)
    if args.execute:
        with TemporaryDirectory() as directory:
            replay(Path(directory) / "fixture", patch)
    print(
        "Synthetic stock task (both policies)",
        "replayed" if args.execute else "records checked",
        "no model calls",
    )


if __name__ == "__main__":
    main()
