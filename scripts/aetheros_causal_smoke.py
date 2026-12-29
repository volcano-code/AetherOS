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
from aetheros.workbench.causal_agent import DIAGNOSES, EDITS, PLANNING  # noqa: E402
from scripts.aetheros_reliable_smoke import replay  # noqa: E402

SOURCE = ROOT / "docs/evidence/r5-03/workbench"


def check(record, outcome):
    same(
        outcome,
        dict(
            public=1,
            independent=2,
            replayed=True,
            calls=[[action, 200] for action in ("causal", "test", "accept", "bundle")],
        ),
    )
    require(record["model"] == "q8" and record["patch"], "unverified stock example")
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", help="requires the local pytest image")
    args = parser.parse_args()
    patch = check(
        *(json.loads((SOURCE / file).read_bytes()) for file in ("summary.json", "result.json"))
    )
    if args.execute:
        with TemporaryDirectory() as tmp:
            replay(Path(tmp) / "fixture", patch)
    print("R5-03 stock example", "replayed" if args.execute else "checked", "no model calls")


if __name__ == "__main__":
    main()
