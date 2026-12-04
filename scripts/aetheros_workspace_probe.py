#!/usr/bin/env python3
"""Offline task → approval → real Hermes registry worker → file-change probe.

Proposals and approvals are explicit host-owned fixtures. The child executes
the pinned registry against temporary, allowlisted text files; no LLM generates
the changes, no shell command is offered to an agent, and no provider is called.
The result does not establish full AIAgent containment or OS sandboxing.
"""

from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.capabilities import CapabilityRegistry  # noqa: E402
from aetheros.effects import EffectCoordinator, EffectStatus  # noqa: E402
from aetheros.effects.gateway import DispatchDenied  # noqa: E402
from aetheros.harness import HarnessSpec  # noqa: E402
from aetheros.integrations.hermes.source import verify_hermes_checkout  # noqa: E402
from aetheros.integrations.hermes.workspace_client import (  # noqa: E402
    WorkspaceWorkerClient,
    WorkspaceWorkerConfig,
)
from aetheros.ledger import SQLiteEventStore  # noqa: E402
from aetheros.ledger.models import canonical_json  # noqa: E402
from aetheros.security.approval import ApprovalRequest, decide  # noqa: E402
from aetheros.tasks import TaskExecutionError, TaskExecutionUnknown, TaskOrchestrator, TaskState  # noqa: E402
from aetheros.tasks.workspace import WorkspaceTaskService  # noqa: E402
from aetheros.tasks.workspace_review_store import WorkspaceReviewStore  # noqa: E402
from aetheros.workspaces.files import WorkspaceSpec  # noqa: E402

BEFORE = "# PROJECT_SOURCE_SENTINEL\ndef add(a, b):\n    return a - b\n"
AFTER = "# REVIEWED_CHANGE_SENTINEL\ndef add(a, b):\n    return a + b\n"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


class ObservedClient:
    """Test instrumentation around the real subprocess client, not a fake worker."""

    def __init__(self, delegate: WorkspaceWorkerClient) -> None:
        self.delegate = delegate
        self.invocations = 0
        self.before_call = None
        self.lose_next_result = False

    @property
    def workspace(self):
        return self.delegate.workspace

    @property
    def session_id(self):
        return self.delegate.session_id

    def invoke(self, arguments, **kwargs):
        if self.before_call is not None:
            self.before_call()
        self.invocations += 1
        result = self.delegate.invoke(arguments, **kwargs)
        if self.lose_next_result:
            self.lose_next_result = False
            # Deliberately discard a successful real write acknowledgement.
            # This tests parent uncertainty handling, not a child timeout.
            raise ConnectionError("synthetic acknowledgement loss after worker completion")
        return result


def run_probe(hermes_root: Path, python_executable: Path) -> dict:
    sha = verify_hermes_checkout(hermes_root)
    checks = ["exact_reviewed_hermes_source"]
    files = ("success.py", "stale.py", "denied.py", "wrong_owner.py", "lost_ack.py")
    with tempfile.TemporaryDirectory(prefix="aetheros-workspace-probe-") as temporary:
        workspace_root = Path(temporary) / "project"
        workspace_root.mkdir()
        for name in files:
            (workspace_root / name).write_text(BEFORE, encoding="utf-8")
        spec = WorkspaceSpec(workspace_root, files, "offline-probe-workspace")
        client = ObservedClient(WorkspaceWorkerClient(WorkspaceWorkerConfig(
            hermes_root=hermes_root, python_executable=python_executable,
            workspace=spec, timeout_seconds=30,
        )))
        capabilities = CapabilityRegistry()
        manifest = spec.manifest
        capability_digest = "sha256:" + manifest.digest
        capabilities.review(manifest, approval=decide(
            ApprovalRequest("probe-workspace-capability", "probe-owner", capability_digest),
            actor_id="probe-owner", action_digest=capability_digest, approve=True,
        ))
        capabilities.pin(client.session_id, manifest)
        harness = HarnessSpec("workspace-probe", "Execute only the exact reviewed text change.")
        with SQLiteEventStore(Path(temporary) / "ledger.sqlite") as store:
            tasks = TaskOrchestrator(store)
            service = WorkspaceTaskService(
                tasks, client, capabilities,
                review_store=WorkspaceReviewStore(Path(temporary) / "private-reviews"),
            )
            effects = EffectCoordinator(store)
            proposals = []

            def prepare(filename):
                task = tasks.create_task(
                    user_id="probe-owner", goal="Review and replace one approved source file",
                    harness=harness, task_id="workspace-probe-" + filename,
                )
                proposal = service.prepare(
                    task.task_id, harness=harness, path=filename, replacement=AFTER,
                    expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
                )
                proposals.append(proposal)
                return proposal

            def approve(proposal, approved=True):
                return decide(
                    proposal.approval_request, actor_id="probe-owner",
                    action_digest=proposal.action.action_digest, approve=approved,
                )

            def effect_status(proposal):
                snapshot = effects.get(proposal.action.stream_id, proposal.action.effect_id)
                require(snapshot is not None, "Expected durable effect record is missing")
                return snapshot.status

            success = prepare("success.py")
            require(client.invocations == 0, "Preparation started a tool worker")
            require((workspace_root / "success.py").read_text() == BEFORE,
                    "Preparation changed the source before approval")
            require(tasks.get_task(success.task_id).state is TaskState.WAITING_APPROVAL,
                    "Prepared task is not waiting for approval")
            require("-    return a - b" in success.preview.unified_diff
                    and "+    return a + b" in success.preview.unified_diff,
                    "Reviewable diff does not show the proposed change")
            checks.append("review_diff_and_wait_without_worker_or_write")

            def check_consumed_before_worker():
                require(effect_status(success) is EffectStatus.DISPATCH_STARTED,
                        "Worker started before the permit was durably consumed")

            client.before_call = check_consumed_before_worker
            success_result = service.execute(success, approve(success))
            client.before_call = None
            require(success_result.status == "applied"
                    and success_result.task.state is TaskState.COMPLETED,
                    "Approved workspace task did not complete")
            require((workspace_root / "success.py").read_text() == AFTER,
                    "Real child worker did not apply the exact approved replacement")
            require(effect_status(success) is EffectStatus.SUCCEEDED,
                    "Successful worker result was not settled")
            require(client.invocations == 1, "One approval caused multiple worker invocations")
            checks.append("durable_consume_precedes_real_registry_worker")
            checks.append("approved_file_write_and_task_completion")

            try:
                service.execute(success, approve(success))
            except (TaskExecutionError, DispatchDenied, ValueError):
                pass
            else:
                raise RuntimeError("Completed task was dispatched again")
            require(client.invocations == 1, "Replay launched another worker")
            checks.append("completed_task_replay_denied")

            stale = prepare("stale.py")
            newer = "# New human revision that must be preserved\n"
            (workspace_root / "stale.py").write_text(newer)
            stale_result = service.execute(stale, approve(stale))
            require(stale_result.status == "rejected"
                    and stale_result.task.state is TaskState.FAILED,
                    "Stale revision was not a definite pre-write rejection")
            require((workspace_root / "stale.py").read_text() == newer,
                    "Worker overwrote a revision created after review")
            require(effect_status(stale) is EffectStatus.FAILED,
                    "Pre-write conflict was not recorded as definite failure")
            checks.append("stale_revision_preserves_external_edit")

            denied = prepare("denied.py")
            count_before_denial = client.invocations
            denial_result = service.execute(denied, approve(denied, approved=False))
            require(denial_result.status == "denied"
                    and denial_result.task.state is TaskState.CANCELLED,
                    "Owner denial did not cancel the proposed change")
            require(client.invocations == count_before_denial
                    and (workspace_root / "denied.py").read_text() == BEFORE,
                    "Owner denial started a worker or changed a file")
            require(effect_status(denied) is EffectStatus.INTENT_RECORDED,
                    "Denied change acquired execution authority")
            checks.append("denied_approval_never_starts_worker")

            wrong = prepare("wrong_owner.py")
            forged_receipt = replace(approve(wrong), decided_by="another-owner")
            try:
                service.execute(wrong, forged_receipt)
            except (TaskExecutionError, DispatchDenied, ValueError):
                pass
            else:
                raise RuntimeError("Wrong owner approved a change")
            require(client.invocations == count_before_denial
                    and tasks.get_task(wrong.task_id).state is TaskState.WAITING_APPROVAL,
                    "Wrong-owner receipt changed task authority")
            checks.append("wrong_owner_receipt_rejected")

            lost = prepare("lost_ack.py")
            client.lose_next_result = True
            try:
                service.execute(lost, approve(lost))
            except TaskExecutionUnknown:
                pass
            else:
                raise RuntimeError("Lost write acknowledgement was not UNKNOWN")
            require((workspace_root / "lost_ack.py").read_text() == AFTER,
                    "Lost-ack test did not perform an actual child-process file write")
            require(effect_status(lost) is EffectStatus.UNKNOWN
                    and tasks.get_task(lost.task_id).state is TaskState.FAILED,
                    "Lost acknowledgement did not retain uncertain effect evidence")
            checks.append("real_write_with_discarded_ack_is_unknown")
            after_loss = client.invocations
            try:
                service.execute(lost, approve(lost))
            except (TaskExecutionError, DispatchDenied, ValueError):
                pass
            else:
                raise RuntimeError("An uncertain write was automatically replayed")
            require(client.invocations == after_loss, "UNKNOWN replay started another child")
            checks.append("unknown_change_replay_denied")

            serialized = "\n".join(
                canonical_json(event.payload)
                for proposal in proposals
                for stream_id in ("task:" + proposal.task_id, proposal.action.stream_id)
                for event in store.verify_stream(stream_id)
            )
            require("PROJECT_SOURCE_SENTINEL" not in serialized
                    and "REVIEWED_CHANGE_SENTINEL" not in serialized,
                    "Raw source/replacement content entered the event ledger")
            checks.append("source_and_diff_content_not_in_ledger")
            require(client.invocations == 3, "Unexpected number of real tool worker invocations")

    return {
        "status": "passed",
        "hermes_commit": sha,
        "python_version": sys.version.split()[0],
        "scope": "host-prepared workspace task with real pinned registry subprocess",
        "checks_passed": len(checks),
        "checks": checks,
        "worker_invocations": client.invocations,
        "confirmed_file_writes": 1,
        "unacknowledged_file_writes_observed": 1,
        "prewrite_revision_conflicts": 1,
        "live_provider_calls": 0,
        "llm_generated_proposal": False,
        "full_hermes_suite_run": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hermes-root", type=Path, default=ROOT / "vendor" / "hermes")
    parser.add_argument("--python", type=Path, default=Path(sys.executable),
                        help="Separately provisioned registry-worker interpreter")
    parser.add_argument("--output", type=Path, help="Optional JSON report destination")
    arguments = parser.parse_args()
    try:
        report = run_probe(
            arguments.hermes_root.expanduser().resolve(), arguments.python.expanduser().absolute(),
        )
    except Exception as exc:
        report = {"status": "failed", "error_type": type(exc).__name__, "error": str(exc)}
    serialized = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if arguments.output:
        arguments.output.parent.mkdir(parents=True, exist_ok=True)
        arguments.output.write_text(serialized, encoding="utf-8")
    print(serialized, end="")
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
