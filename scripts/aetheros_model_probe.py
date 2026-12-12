#!/usr/bin/env python3
"""Offline only. Pinned AIAgent and Docker, synthetic Issue, provider and consent."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.effects.gateway import content_digest  # noqa: E402
from aetheros.harness import HarnessSpec  # noqa: E402
from aetheros.integrations.github import GitHubIssueSnapshot  # noqa: E402
from aetheros.integrations.hermes.completion import MODEL, ProposalBudget, Provider  # noqa: E402
from aetheros.integrations.hermes.proposal_runtime import DockerProposalRuntime  # noqa: E402
from aetheros.ledger import ConcurrentAppendError, SQLiteEventStore  # noqa: E402
from aetheros.ledger.models import canonical_json  # noqa: E402
from aetheros.tasks import TaskOrchestrator  # noqa: E402
from aetheros.tasks.model_proposal import ProposalContext  # noqa: E402
from aetheros.tasks.proposal_run import propose, proposal_stream_id  # noqa: E402
from aetheros.testing.backend import DockerTestBackend  # noqa: E402
from aetheros.testing.snapshot import SnapshotStore  # noqa: E402
from scripts.aetheros_test_execution_probe import (  # noqa: E402
    AFTER, BEFORE, OUTPUT_SENTINEL, _reviewed_edit_case, _run_backend_case, _simple_tests, require,
)

ORACLE = _simple_tests(
    "from addition import add\n"
    "for a, b, expected in [(2, 3, 5), (7, -2, 5), (-4, 0, -4), (-5, -6, -11)]:\n"
    "    with self.subTest(a=a, b=b):\n"
    "        self.assertEqual(add(a, b), expected)\n"
    f"print({OUTPUT_SENTINEL!r})"
)


def context_for(task_id):
    timestamp = "2026-12-12T00:00:00Z"
    issue = GitHubIssueSnapshot(
        "fixture/arithmetic", 42, 99, 7, "https://github.com/fixture/arithmetic/issues/7",
        "Fix addition", "add returns a difference. Make it add the two numbers.",
        "open", 1, "fixture", timestamp, timestamp, False,
    )
    return ProposalContext(issue, "a" * 40, "addition.py", BEFORE, task_id)


def fixture(mode):
    async def complete(body):
        if mode == "deadline":
            await asyncio.sleep(120)
        request = json.loads(body)
        goal = json.loads(request["messages"][-1]["content"])
        require(OUTPUT_SENTINEL not in str(goal) and goal["input"]["source"] == BEFORE,
                "Unapproved context")
        reply = {**goal["reply"], "replacement": AFTER, "explanation": "Use addition."}
        if mode == "wrong_path":
            reply["path"] = "tests/test_contract.py"
        return canonical_json({
            "model": MODEL,
            "choices": [{"finish_reason": "stop", "message": {
                "role": "assistant", "content": canonical_json(reply),
            }}],
            # No synthetic token counts in the report.
        }).encode()
    return Provider(complete)


def execute(runtime, store, context, harness, mode, reports):
    provider = fixture(mode)
    budget = ProposalBudget(wall_seconds=25 if mode == "deadline" else 60)

    def submit():
        return asyncio.run(propose(
            store, context, harness=harness, runtime=runtime, provider=provider, budget=budget,
        ))

    result = submit()
    reports[mode] = result.report
    events = store.verify_stream(proposal_stream_id(context.task_id))
    require(len(events) == 2 and content_digest(events[-1].payload) == content_digest(result.report),
            "Missing or changed proposal settlement")
    require(result.report["runtime"].get("cleanup_confirmed"), "Container cleanup unconfirmed")
    try:
        submit()
    except ConcurrentAppendError:
        reports[mode] = {**result.report, "replay_denied": True}
    else:
        raise RuntimeError("Replayed a consumed proposal slot")
    return result


def offline_probe(args, report):
    runtime = DockerProposalRuntime(args.image_id)
    backend = DockerTestBackend(args.test_image_id)
    reports = report["cases"]
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        snapshots = SnapshotStore(root / "snapshots")
        _, _, before = _run_backend_case(
            root, snapshots, backend, "baseline", ORACLE, source=BEFORE,
        )
        report["oracle"] = {
            "sha256": hashlib.sha256(ORACLE.encode()).hexdigest(),
            "baseline": before.status, "cases": 4,
        }
        require(before.status == "failed" and "AssertionError" in before.stderr
                and "Ran 1 test" in before.stderr, "Oracle failed to reproduce the bug")

        def prepare(service, task_id, harness, expires_at):
            ctx = context_for(task_id)
            result = execute(runtime, service.tasks.store, ctx, harness, "valid", reports)
            require(result.candidate is not None, "Expected valid fixture proposal")
            return service.prepare_candidate(ctx, result.candidate, harness=harness, expires_at=expires_at)

        report["edit_test"] = _reviewed_edit_case(
            root, snapshots, backend, ROOT / "vendor" / "hermes",
            Path(args.hermes_python).absolute(), model_prepare=prepare, test_source=ORACLE,
        )
        for mode, expected in (("wrong_path", ("rejected", "path_mismatch")),
                               ("deadline", ("unknown", "deadline"))):
            with SQLiteEventStore(root / (mode + ".sqlite")) as store:
                harness = HarnessSpec("negative", "Return only JSON.", model_route="offline-fixture-v1")
                task = TaskOrchestrator(store).create_task(
                    user_id="probe", goal="Fix addition", harness=harness,
                )
                ctx = context_for(task.task_id)
                result = execute(runtime, store, ctx, harness, mode, reports)
                require(result.candidate is None and
                        (result.report["status"], result.report["reason"]) == expected,
                        "Unexpected negative outcome")
                require(result.report["provider_attempts"] == 1, "Fixture did not reach broker")
                require(len(store.verify_stream(TaskOrchestrator.stream_id(task.task_id))) == 1,
                        "Invalid proposal changed the task")
        require(all(case["live_attempts"] == 0 for case in reports.values()), "External call")
        report["status"] = "passed"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image-id", required=True)
    parser.add_argument("--test-image-id", required=True)
    parser.add_argument("--hermes-python", default=sys.executable)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = {
        "version": 1, "mode": "offline", "provider": "simulated", "approval": "host_fixture",
        "issue": "synthetic", "live_gate": "not_run", "status": "failed", "cases": {},
        "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "dirty": bool(subprocess.check_output(["git", "status", "--porcelain", "--", ".", ":(exclude)artifacts"], cwd=ROOT)),
    }
    try:
        offline_probe(args, report)
    except Exception as exc:
        report["failure_type"] = type(exc).__name__
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(report, output, indent=2)
        output.write("\n")
    print(report["status"], {key: case["reason"] for key, case in report["cases"].items()})
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
