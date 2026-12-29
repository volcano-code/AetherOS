#!/usr/bin/env python3
"""Verify the synthetic R5-03 browser trace and optionally replay the stored patch."""

import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.history.admission import require  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402
from aetheros.workbench import causal_retry  # noqa: E402
from aetheros.workbench.causal_agent import DIAGNOSES, EDITS, PLANNING  # noqa: E402
from scripts.aetheros_reliable_smoke import replay  # noqa: E402

SOURCE = ROOT / "docs/evidence/r5-03/workbench"


def _approved(record, outcome, action):
    same(
        outcome,
        dict(
            public=1,
            independent=2,
            replayed=True,
            calls=[[action, 200] for action in (action, "test", "accept", "bundle")],
        ),
    )
    require(record["model"] == "q8" and record["patch"], "unverified stock example")


def check(record, outcome):
    _approved(record, outcome, "causal")
    steps = record["steps"]
    require(2 <= len(steps) <= DIAGNOSES + EDITS, "unexpected length")
    counts = dict(diagnostics=0, edits=0, model_executions=0, rule_executions=0)
    stage = "diagnose"
    for i, row in enumerate(steps, 1):
        require(
            row["round"] == i
            and stage == row["stage"]
            and all(type(row[k]) is int and row[k] > 0 for k in ("tokens", "elapsed_ms")),
            "wrong step or usage",
        )
        if stage in PLANNING:
            require(
                row["executed"] is False
                and row["result"] == ("fallback" if row["error"] else "diagnosed")
                and row["evidence"]["failed"] == 2
                and row["evidence"]["stable"] == 1
                and row["anchors"]
                and row["tool"] in ("data", "exception", "branch", "contract"),
                "unverified diagnosis",
            )
            counts["diagnostics"] += 1
            stage = "edit" if counts["edits"] == 0 else "correct"
            continue
        counts["edits"] += 1
        require(
            row["result"] in ("rejected", "failed", "public_pass")
            and row["executed"] is (row["result"] != "rejected"),
            "unverified edit",
        )
        stage = "correct"
        if row["executed"]:
            counts["model_executions"] += 1
            passed = row["result"] == "public_pass"
            require(
                passed == (i == len(steps))
                and type(row["failed"]) is int
                and (row["failed"] == 0 if passed else row["failed"] > 0),
                "unexpected result",
            )
            if not passed and counts["diagnostics"] == 1:
                stage = "reconsider"
    require(
        counts["diagnostics"] <= DIAGNOSES
        and counts["edits"] <= EDITS
        and steps[-1]["result"] == "public_pass",
        "edit budget or result",
    )
    same(counts, record["counts"])
    for field in ("tokens", "elapsed_ms"):
        same(record[field], sum(row[field] for row in steps))
    return record["patch"]


def check_retry(record, outcome):
    _approved(record, outcome, "causal_retry")
    steps = record["steps"]
    require(1 <= len(steps) <= causal_retry.EDITS, "edit cap")
    calls = iter(record["requests"])
    counts = dict(diagnostics=0, edits=len(steps), written=0, model_executions=0, rule_executions=0)
    for i, row in enumerate(steps, 1):
        route = row.get("route")
        selected = row["format"] == "option"
        passed = row["result"] == "public_pass"
        require(
            row["round"] == i
            and row["stage"] == ("edit" if i == 1 else "correct")
            and row["result"] in ("public_pass", "failed", "rejected")
            and row["executed"] is (row["result"] != "rejected")
            and passed == (i == len(steps))
            and passed == (row["error"] is None),
            "unverified edit",
        )
        if row["executed"]:
            require(
                type(row["failed"]) is int
                and (row["failed"] == 0 if passed else row["failed"] > 0),
                "unexpected result",
            )
        stages = []
        if route:
            require(
                i > 1
                and type(route["offered"]) is int
                and 1 <= route["offered"] <= causal_retry.OPTIONS,
                "unregistered menu",
            )
            require(
                route["choice"] in [f"M{n + 1}" for n in range(route["offered"])]
                if selected
                else route["choice"] == "write",
                "wrong selection",
            )
            require(
                (route["prediction"] is None and not selected)
                if route["error"]
                else route["prediction"] in causal_retry.PREDICTIONS,
                "invalid prediction",
            )
            effect = None
            if row["executed"]:
                effect = (
                    "regression"
                    if row["regressed"]
                    else "all"
                    if passed
                    else "partial"
                    if row["repaired"]
                    else "none"
                )
            same(route["outcome"], effect)
            counts["diagnostics"] += 1
            stages.append("reconsider")
        if selected:
            require(route and row["executed"] and row.get("intervention"), "unoffered action")
            counts["rule_executions"] += 1
        else:
            require(
                row["format"] in (("fix", "other") if row["executed"] else (None,)), "edit source"
            )
            counts["written"] += 1
            counts["model_executions"] += int(row["executed"])
            stages.append(row["stage"])
        parts = [next(calls, None) for _ in stages]
        for stage, part in zip(stages, parts, strict=True):
            require(
                part
                and part["stage"] == stage
                and all(type(part[k]) is int and part[k] > 0 for k in ("tokens", "elapsed_ms")),
                "wrong request or usage",
            )
        for field in ("tokens", "elapsed_ms"):
            same(row[field], sum(v[field] for v in parts))
    require(
        next(calls, None) is None and counts["diagnostics"] <= causal_retry.REVISITS,
        "extra requests",
    )
    same(counts, record["counts"])
    same(
        [record["method"], record["origin"]],
        ["selected", "grammar"] if steps[-1]["format"] == "option" else ["written", "model"],
    )
    for field in ("tokens", "elapsed_ms"):
        same(record[field], sum(row[field] for row in steps))
    return record["patch"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", help="requires the local pytest image")
    args = parser.parse_args()
    for name, path, validate in (
        ("R5-03.1", SOURCE, check),
        ("R5-03.2", SOURCE / "retry", check_retry),
    ):
        patch = validate(
            *(json.loads((path / file).read_bytes()) for file in ("summary.json", "result.json"))
        )
        if args.execute:
            with TemporaryDirectory() as tmp:
                replay(Path(tmp) / "fixture", patch)
        print(name, "stock example", "replayed" if args.execute else "checked", "no model calls")


if __name__ == "__main__":
    main()
