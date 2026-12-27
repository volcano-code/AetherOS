#!/usr/bin/env python3
"""Repeat the published humanize negative control in four isolated runs without a model."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.history.admit_runner import fingerprint, hashes  # noqa: E402
from aetheros.workbench import acceptance, delivery_bundle, delivery_receipts  # noqa: E402

SAMPLES = ROOT / "docs/evidence/r4-23"
HUMANIZE = "aaaa0569cbce0cbcfee18d3047a0b77c9c86a6c1428089b207bc7018e466f647"
REJECTED = "8f073b5730e9a446b40f94b6c6ca8bc0032ae02003bf2fd692fa61262703c774"


def original():
    control = delivery_bundle.load(SAMPLES / "record.json")["controls"]["blocked"]
    require(fingerprint(control) == REJECTED, "wrong negative control")
    doc = delivery_bundle.load(SAMPLES / "deliveries/humanize/bundle.json")
    delivery_bundle.check_digest(doc, HUMANIZE)
    return control, doc


def verify(runs):
    control, doc = original()
    job = control["job"]
    require(
        set(runs) == set(acceptance.PHASES)
        and all(set(pair) == {"before", "after"} for pair in runs.values()),
        "expected both partitions",
    )
    delivery_receipts.check_stages(
        doc["package"]["contract"],
        job,
        control["changed"],
        job["checks"]["public"]["after"]["source"],
        runs,
    )
    public = runs["public"]["after"]
    hidden = runs["independent"]["after"]
    require(
        job["status"] == "independent_failed"
        and not public["failed"]
        and hidden["failed_indices"] == [3],
        "single-item regression not detected",
    )
    return dict(public=public["total"], independent=hidden["total"], failed=hidden["failed"])


def check_export(contract, job, modules):
    try:
        delivery_bundle.export(contract, job, modules)
    except ValueError as exc:
        require(str(exc) == "independent check required", "unexpected reason for refusal")
        return
    raise ValueError("rejected candidate could be exported")


def reproduce(spec, dependencies):
    control, doc = original()
    contract, _ = delivery_bundle._identify(spec, dependencies, doc, HUMANIZE)
    parent = contract.plan.parent
    # Recreate the original operator's single insertion in memory. No patch input or writeback.
    name = "src/humanize/lists.py"
    anchor = b"    if len(items) == 1:"
    inserted = b'    if len(items) < 2:\n        return ""\n'
    modules = {name: parent[name].replace(anchor, inserted + anchor, 1)}
    require(hashes(modules) == control["changed"], "different negative patch")
    job = control["job"]
    for stage in acceptance.PHASES:
        acceptance.inspect(contract, job, modules, stage)
    runs = delivery_bundle._rerun(contract, control, parent, parent | modules)
    result = verify(runs)
    check_export(contract, job, modules)
    return runs, result


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--repository", required=True, metavar="PATH::PARENT")
    cli.add_argument("--test-dependency", action="append", required=True)
    cli.add_argument("--output", required=True, type=Path)
    args = cli.parse_args()
    if args.output.exists() or args.output.is_symlink() or not args.output.parent.is_dir():
        cli.error("use a new output file in a private directory")
    try:
        runs, summary = reproduce(args.repository, args.test_dependency)
        save_new(args.output, dict(control=REJECTED, export="refused", runs=runs))
    except Exception as exc:
        print(json.dumps(dict(status="blocked", reason=type(exc).__name__)), file=sys.stderr)
        return 1
    print(json.dumps(dict(status="independent_failed", export="refused", **summary)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
