#!/usr/bin/env python3
"""Freeze a public development manifest and a whole-file private commitment.

The public check never opens a holdout. Private QA has no provider or repair
path. Its fixed summary cannot identify an item, input, family, or answer.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.evaluation import TASKS  # noqa: E402
from aetheros.evaluation.catalog import development_metadata  # noqa: E402
from aetheros.evaluation.oracle import _grade_snapshot  # noqa: E402
from aetheros.evaluation.split import commitment, private_bytes, verify_commitment  # noqa: E402
from aetheros.integrations.hermes.completion import MODEL  # noqa: E402
from aetheros.integrations.hermes.proposal_runtime import LOCK, bridge_digest  # noqa: E402
from aetheros.integrations.hermes.source import EXPECTED_HERMES_SHA  # noqa: E402
from aetheros.integrations.hermes.workspace_client import parse_protocol_json  # noqa: E402
from aetheros.ledger.models import canonical_json  # noqa: E402
from aetheros.testing.backend import DockerTestBackend, TestLimits  # noqa: E402
from scripts.aetheros_repair_probe import HARNESS  # noqa: E402

DATA = ROOT / "evals" / "v1"
MANIFEST = DATA / "development.json"
SEAL = DATA / "holdout.lock.json"
PREVIOUS = DATA / "runtime-r3.json"
AGENT_RUNTIME = DATA / "runtime-r3-agent.json"
RUNTIME = DATA / "runtime-r3-metrics.json"
SEAL_SHA = "c661e40160adfea5754f474a6638db6c64b204ed7274e4f11e5361d312705ba8"
FROZEN_SHA = "151c7eb582fc129bbab041227c85595aba0e24069cbe744139b8c60235ae0971"
RUNTIME_SHA = "901c669d9f16cdc0a2f8e7b6bddb045a38c3facbf915bd033e15090fca5b4710"
AGENT_SHA = "159997ca12353f8af80253005558e62a5050c9e722c98e279ab98e7f61980c27"
PREVIOUS_SHA = "ea508c771859ea90b50e8d3f718bddb3839842d95c3e607397b9174c92c291aa"
SHARED = ("aetheros/evaluation/oracle.py", "aetheros/tasks/model_proposal.py",
          "aetheros/tasks/repair.py", "aetheros/integrations/hermes/completion.py")
ADDITIONAL = ("aetheros/tasks/agent_turn.py", "aetheros/evaluation/agent_cases.py",
              "aetheros/evaluation/__init__.py", "aetheros/tasks/proposal_run.py", "aetheros/integrations/hermes/proposal_runtime.py",
              "aetheros/integrations/hermes/local_qwen.py", "aetheros/integrations/hermes/qwen_worker.py")


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _document(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode()


def development_manifest():
    tasks = []
    for case in TASKS.values():
        tasks.append({
            **case.manifest(), **development_metadata(case),
            "development_cases": len(case.development.outcomes),
            "independent_cases": len(case.independent.outcomes),
            "issue_sha256": _sha(case.issue.encode()),
            "candidate_sha256": {name: _sha(getattr(case, name).encode())
                                 for name in ("first", "reference", "equivalent")},
        })
    if (len(tasks) != 10 or len({t["source"] for t in tasks}) != 10
            or len({t["family"] for t in tasks}) != 10 or len({t["category"] for t in tasks}) < 5):
        raise ValueError("invalid development split")
    return {"version": 1, "split": "development", "tasks": tasks, "protocol": {
        "route": HARNESS.model_route, "protocol_model": MODEL, "real_inference": "not_run",
        "harness_digest": HARNESS.digest, "hermes_commit": EXPECTED_HERMES_SHA,
        "hermes_lock_sha256": LOCK, "bridge_sha256": bridge_digest(),
        "fixture_policy": {"default": ["first", "equivalent"], "pagination": ["reference"],
                           "timezone": ["first", "first"]},
        "repair_trigger": "confirmed_development_mismatch_only",
        "test_limits": TestLimits().to_dict(),
        "code_sha256": {name: _sha((ROOT / name).read_bytes()) for name in (
            "aetheros/tasks/model_proposal.py", "aetheros/tasks/repair.py",
            "aetheros/integrations/hermes/completion.py", "aetheros/evaluation/oracle.py",
            "aetheros/evaluation/split.py", "aetheros/testing/backend.py",
            "aetheros/evaluation/private_driver.py",
            "scripts/ci/evaluation_trial.py", "scripts/aetheros_repair_probe.py",
        )},
    }}


def _manifest_digest():
    # Preserve the exact bytes used to seal v1. Only the listed shared code
    # paths may differ, and their current bytes must match the new lock.
    raw, runtime = MANIFEST.read_bytes(), RUNTIME.read_bytes()
    if (_sha(raw) != FROZEN_SHA or _sha(runtime) != RUNTIME_SHA
            or _sha(AGENT_RUNTIME.read_bytes()) != AGENT_SHA
            or _sha(PREVIOUS.read_bytes()) != PREVIOUS_SHA):
        raise ValueError("unrecognized development profile")
    expected = parse_protocol_json(raw)
    actual = development_manifest()
    code = actual["protocol"]["code_sha256"]
    changes = {name: code[name] for name in SHARED}
    changes.update({name: _sha((ROOT / name).read_bytes()) for name in ADDITIONAL})
    current = {"version": 4, "previous_runtime_sha256": AGENT_SHA, "base_manifest_sha256": FROZEN_SHA,
               "route": "offline-fixture-v1", "code_sha256": changes}
    if runtime != _document(current):
        raise ValueError("runtime profile drift")
    expected["protocol"]["code_sha256"].update({name: code[name] for name in SHARED})
    if _document(expected) != _document(actual):
        raise ValueError("development profile drift")
    return FROZEN_SHA


def check_public():
    raw = SEAL.read_bytes()
    if _sha(raw) != SEAL_SHA:
        raise ValueError("unexpected historical seal")
    lock = parse_protocol_json(raw)
    expected = {"version": 1, "split": "holdout", "count": 10, "screen_version": 1,
                "sha256": lock.get("sha256"), "development_manifest_sha256": _manifest_digest()}
    if (not re.fullmatch("[a-f0-9]{64}", str(lock.get("sha256")))
            or canonical_json(lock) != canonical_json(expected)):
        raise ValueError("invalid public commitment")
    return lock


def _private(path):
    if path.resolve().is_relative_to(ROOT):
        raise ValueError("keep private material outside the checkout")
    return private_bytes(path)


def verify_private(path, image_id, output):
    lock = check_public()
    tasks = verify_commitment(_private(path), lock["development_manifest_sha256"], lock)
    backend = DockerTestBackend(image_id)
    checks = 0
    for task in tasks:
        for suite in ("development", "independent"):
            for variant in ("before", "reference", "equivalent"):
                result = _grade_snapshot(task, getattr(task, variant), backend, suite)
                expected = "failed" if variant == "before" else "passed"
                if (result.status != expected or not result.total or result.matched is None
                        or (result.matched == result.total) != (expected == "passed")):
                    raise ValueError("fixture QA incomplete")
                checks += 1
    report = {
        "version": 1, "status": "passed", "scope": "sealed_fixture_validation_only",
        "lock": lock, "model_attempts": 0, "agent_scores": None, "checks": checks,
        "image_id": backend.image_id, "backend_digest": backend.digest,
    }
    with output.open("xb") as f:
        f.write(_document(report))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="Verify only the public manifest and commitment")
    seal = commands.add_parser("seal", help="Restore only the original missing lock against the frozen public v1 manifest")
    verify = commands.add_parser("verify", help="Run sealed fixture controls, no inference")
    for command in (seal, verify):
        command.add_argument("--private-file", required=True, type=Path)
    verify.add_argument("--image-id", required=True)
    verify.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", SyntaxWarning)
            if args.command == "seal":
                # Restore only the original commitment against the frozen manifest.
                if SEAL.exists():
                    raise ValueError("commitment already exists")
                lock = commitment(_private(args.private_file), _manifest_digest())
                if _sha(_document(lock)) != SEAL_SHA:
                    raise ValueError("commitment mismatch")
                with SEAL.open("xb") as file:
                    file.write(_document(lock))
            elif args.command == "verify":
                verify_private(args.private_file, args.image_id, args.output)
            else:
                check_public()
    except Exception:
        print("blocked", args.command, "split_check_failed", file=sys.stderr)
        return 1
    print("passed", args.command)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
