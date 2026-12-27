#!/usr/bin/env python3
"""Prepare a local native acceptance contract for a pinned Git snapshot. No generator or API."""

import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.workbench import acceptance, delivery_bundle, native_partition  # noqa: E402


def prepare(args):
    require(
        not args.output.exists() and not args.output.is_symlink() and args.output.parent.is_dir(),
        "use a fresh output file",
    )
    parent = args.repository.rpartition("::")[2]
    require(re.fullmatch(r"[0-9a-f]{40}", parent), "pin the source revision")
    plan = native_partition.plan_for(
        args.repository, args.test_revision or parent, args.suite, args.test_dependency
    )
    contract = acceptance.calibrate(plan, args.public)
    pin = acceptance.write(contract, args.output)
    failures = set(contract.record["parent"]["failed_indices"])
    return dict(
        contract.summary(),
        pin=pin,
        parent=parent,
        independent_failures=len(failures.intersection(contract.indices("independent"))),
    )


def report(args):
    from aetheros.workbench import delivery_report

    return delivery_report.summarize(args.folder, delivery_bundle.load(args.folder / "record.json"))


def audit(args):
    from aetheros.workbench import delivery_receipts

    return delivery_receipts.audit(
        delivery_bundle.load(args.bundle), delivery_bundle.load(args.receipt), args.expected
    )


def rehearse(args):
    require(
        not args.output.exists() and not args.output.is_symlink() and args.output.parent.is_dir(),
        "use a fresh output file",
    )
    result = delivery_bundle.rehearse(
        args.repository, args.test_dependency, delivery_bundle.load(args.bundle), args.expected
    )
    save_new(args.output, result)
    return {key: v for key, v in result.items() if key != "runs"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    cmd = commands.add_parser(
        "prepare", help="Run a trusted parent and optional adjacent reference offline"
    )
    cmd.add_argument("--repository", required=True, metavar="PATH::PARENT")
    cmd.add_argument("--test-revision", help="Optional direct child that supplied the tests")
    cmd.add_argument("--test-dependency", action="append", default=[])
    cmd.add_argument("--suite", required=True, help="A local allowlisted test file or test class")
    cmd.add_argument(
        "--public", type=int, nargs="+", help="Sorted zero-based positions, default first failure"
    )
    cmd.add_argument("--output", type=Path, required=True)
    cmd.set_defaults(action=prepare)
    trial = commands.add_parser(
        "rehearse", help="Apply and reverse an approved delivery on a fresh snapshot"
    )
    trial.add_argument("--repository", required=True, metavar="PATH::PARENT")
    trial.add_argument("--test-dependency", action="append", default=[])
    trial.add_argument("--bundle", type=Path, required=True)
    trial.add_argument(
        "--expected", required=True, help="Package digest from the authenticated review screen"
    )
    trial.add_argument("--output", type=Path, required=True)
    trial.set_defaults(action=rehearse)
    receipt = commands.add_parser(
        "audit", help="Check archived records without Docker, Git snapshots or a model"
    )
    receipt.add_argument("--bundle", type=Path, required=True)
    receipt.add_argument("--receipt", type=Path, required=True)
    receipt.add_argument("--expected", required=True)
    receipt.set_defaults(action=audit)
    published = commands.add_parser(
        "report", help="Verify all published development delivery receipts"
    )
    published.add_argument(
        "--folder", type=Path, default=Path(__file__).resolve().parents[1] / "docs/evidence/r4-23"
    )
    published.set_defaults(action=report)
    args = parser.parse_args(argv)
    try:
        result = args.action(args)
    except Exception as exc:
        print(json.dumps(dict(stage=args.command, status="blocked", reason=type(exc).__name__)))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
