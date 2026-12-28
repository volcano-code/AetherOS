#!/usr/bin/env python3
"""Two-file synthetic delivery rehearsal. Uses only local test images, no model or external project."""

import argparse
import json
import subprocess
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history.admission import require  # noqa: E402
from aetheros.history.admit_runner import fingerprint  # noqa: E402
from aetheros.workbench import (
    acceptance,
    atomic_edit,
    delivery_bundle,
    delivery_receipts,
    native_partition,
)  # noqa: E402
from aetheros.workbench.local_repository import ENV, Repository, git  # noqa: E402
from scripts import aetheros_edit, aetheros_rule_example  # noqa: E402

EVIDENCE = Path(__file__).resolve().parents[1] / "docs/evidence/r5-01/workbench"
EXPECTED = "70d6cef692affa612989ceff133ae352e0894e3146a97de762c539ffafb471ac"
# Reproduce the exact Git object used by the recorded model delivery.
FIXTURE_DATE = "2026-12-28T22:19:18+08:00"
EDITS = [
    dict(at="A:2", op="before", new="delta = adjust(extra)"),
    dict(at="A:3", op="delete", new=""),
    dict(at="A:4", op="replace", new="return base + delta"),
    dict(at="B", op="rewrite", new="def adjust(extra):\n    return extra"),
]


def create(root):
    aetheros_rule_example.create(root)
    module = root / "stock.py"
    module.write_text(
        "from helper import adjust\n\ndef add_units(current, extra):\n    base = current\n    quantity = adjust(extra)\n    return base - quantity\n"
    )
    (root / "helper.py").write_text("def adjust(extra):\n    return extra * 2\n")
    git(root, "add", "stock.py", "helper.py")
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=demo@example.invalid",
            "commit",
            "-qm",
            "Two-file fixture",
        ],
        cwd=root,
        check=True,
        stdin=subprocess.DEVNULL,
        env=dict(ENV, GIT_AUTHOR_DATE=FIXTURE_DATE, GIT_COMMITTER_DATE=FIXTURE_DATE),
    )
    module.write_text(module.read_text() + "\n# Uncommitted operator note.\n")
    return str(root) + "::" + git(root, "rev-parse", "HEAD").decode().strip()


def run(root):
    spec = create(root)
    repo = Repository.open(spec)
    original = {p: p.read_bytes() for p in root.rglob("*.py")}
    sites = aetheros_edit.select(repo, ["A=stock.py:3", "B=helper.py:1"])
    output = atomic_edit.render(repo, sites, EDITS)
    _, modules, diff = output
    require(atomic_edit.from_diff(repo, sites, diff) == output, "roundtrip")
    plan = native_partition.plan_for(spec, repo.revision, "tests/test_stock.py", ())
    contract = acceptance.calibrate(plan, [0])
    contract.validate()
    # Both edits must matter. Check each incomplete patch against the public test.
    for name, data in modules.items():
        single = native_partition.run(plan, plan.parent | {name: data}, contract.indices("public"))
        require(
            single["status"] == "completed" and single["failed"] == 1, "single-file control passed"
        )
    receipt = fingerprint([atomic_edit.VERSION, sites, EDITS, diff])
    decision = dict(policy=atomic_edit.VERSION, origin="operator")
    attempt = dict(
        summary=dict(decision=decision), diff=diff, receipt=receipt, tokens=0, elapsed_ms=0
    )
    job = dict(
        id=uuid4().hex,
        repo=repo.key,
        revision=repo.revision,
        round=1,
        contract=contract.binding,
        status="review",
        attempts=[attempt],
        binding=fingerprint([receipt, contract.binding]),
    )
    for stage in ("public", "independent"):
        acceptance.approve(contract, job, modules, stage)
        acceptance.perform(contract, job, modules, stage, lambda: None)
    doc = delivery_bundle.export(contract, job, modules)
    replay = delivery_bundle.rehearse(spec, [], doc, doc["digest"])
    audit = delivery_receipts.audit(doc, replay, doc["digest"])
    require(original == {p: p.read_bytes() for p in root.rglob("*.py")}, "working tree changed")
    require(audit["changed"] == ["helper.py", "stock.py"], "partial delivery")
    return dict(
        kind="synthetic",
        origin=audit["origin"],
        files=audit["changed"],
        single_file_rejections=2,
        public=audit["public"],
        independent=audit["independent"],
        restored=replay["original"] == replay["restored"],
        model_calls=0,
    )


def replay_model(root):
    spec = create(root)
    doc = delivery_bundle.load(EVIDENCE / "bundle.json")
    replay = delivery_bundle.rehearse(spec, [], doc, EXPECTED)
    delivery_receipts.audit(doc, replay, EXPECTED)
    return replay


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument(
        "--replay-model",
        action="store_true",
        help="rerun the recorded model patch without generating a new answer",
    )
    mode.add_argument(
        "--create",
        type=Path,
        metavar="NEW_DIRECTORY",
        help="write just the two-file fixture for interactive use",
    )
    args = cli.parse_args()
    if args.create:
        print(create(args.create.absolute()))
    else:
        with TemporaryDirectory() as folder:
            action = replay_model if args.replay_model else run
            print(json.dumps(action(Path(folder) / "fixture"), sort_keys=True))
