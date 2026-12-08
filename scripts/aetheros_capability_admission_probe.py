#!/usr/bin/env python3
"""Verify durable capability admission across fresh hosts and a real Hermes worker.

Only the producer grants and pins its synthetic workspace capability. Consumers
use a mutation-refusing view of the production durable registry and must recover
the original admission without re-review or re-pinning. Action decisions use the
production credential/Inbox boundary in process; capability administration remains
an explicit trusted-host fixture. Revocation is checked before workspace claim,
not advertised as cancellation of a child that already consumed its permit.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.approvals.adapters import WorkspaceApprovalAdapter  # noqa: E402
from aetheros.approvals.cli import open_credentials  # noqa: E402
from aetheros.approvals.service import ApprovalInbox  # noqa: E402
from aetheros.capabilities import (  # noqa: E402
    CapabilityAdmissionError, DurableCapabilityRegistry,
)
from aetheros.delivery.artifacts import DeliveryArtifactStore  # noqa: E402
from aetheros.effects import EffectCoordinator, EffectStatus  # noqa: E402
from aetheros.effects.gateway import DispatchDenied, content_digest  # noqa: E402
from aetheros.harness import HarnessSpec  # noqa: E402
from aetheros.integrations.hermes.source import verify_hermes_checkout  # noqa: E402
from aetheros.integrations.hermes.workspace_client import (  # noqa: E402
    WorkspaceWorkerClient, WorkspaceWorkerConfig,
)
from aetheros.ledger import ConcurrentAppendError  # noqa: E402
from aetheros.security.approval import ApprovalRequest, ApprovalStatus, decide  # noqa: E402
from aetheros.tasks import TaskExecutionError, TaskOrchestrator, TaskState  # noqa: E402
from aetheros.tasks.workspace import WorkspaceTaskService  # noqa: E402
from aetheros.tasks.workspace_recovery import WorkspaceReviewRecovery  # noqa: E402
from aetheros.tasks.workspace_review_store import WorkspaceReviewStore  # noqa: E402
from aetheros.workspaces.files import WorkspaceSpec  # noqa: E402

OWNER = "capability-probe-owner"
BEFORE = "# CAPABILITY_PROBE_SOURCE\ndef add(a, b):\n    return a - b\n"
AFTER = "# CAPABILITY_PROBE_SOURCE\ndef add(a, b):\n    return a + b\n"
HARNESS = HarnessSpec("durable-capability-probe", "Apply only the exact reviewed change.")
_REJECTIONS = (CapabilityAdmissionError, DispatchDenied, TaskExecutionError, ConcurrentAppendError)


class ProbeFailure(RuntimeError):
    """Only fixed probe codes may enter the distributable failure report."""


def require(condition, code):
    if not condition:
        raise ProbeFailure(code)


def rejected(operation, code):
    try:
        operation()
    except _REJECTIONS as error:
        return type(error).__name__
    raise ProbeFailure(code)


class ReadOnlyAdmission(DurableCapabilityRegistry):
    """Probe assertion, not a security sandbox: consumers must not re-admit."""

    def review(self, *args, **kwargs):
        raise ProbeFailure("consumer_attempted_capability_review")

    def pin(self, *args, **kwargs):
        raise ProbeFailure("consumer_attempted_session_pin")

    def migrate_pin(self, *args, **kwargs):
        raise ProbeFailure("consumer_attempted_pin_migration")

    def revoke(self, *args, **kwargs):
        raise ProbeFailure("consumer_attempted_capability_mutation")


@contextmanager
def observed_worker_calls():
    """Count every production invoke, including any accidental restore call."""
    calls = []
    original = WorkspaceWorkerClient.invoke

    def invoke(client, arguments, **kwargs):
        calls.append(content_digest(arguments))
        return original(client, arguments, **kwargs)

    with patch.object(WorkspaceWorkerClient, "invoke", invoke):
        yield calls


def approval(digest, label):
    return decide(
        ApprovalRequest("capability-probe:" + label, OWNER, digest),
        actor_id=OWNER, action_digest=digest, approve=True,
    )


def registry(store, directory, *, read_only=False):
    kind = ReadOnlyAdmission if read_only else DurableCapabilityRegistry
    return kind(store, DeliveryArtifactStore(directory / "capability-artifacts"), owner_id=OWNER)


def authority_history(store, heads):
    result = {}
    for stream in heads:
        events = store.verify_stream(stream)
        require(bool(events), "authority_stream_disappeared")
        result[stream] = {"head": events[-1].event_hash, "events": len(events)}
    return result


def snapshot_data(capabilities, store, configuration):
    workspace = WorkspaceSpec.from_dict(configuration["workspace"])
    snapshot = capabilities.admission_snapshot(
        configuration["session_id"], workspace.manifest.plugin_id, owner_id=OWNER,
    )
    return {
        "owner_id": snapshot.owner_id,
        "session_id": snapshot.pin.session_id,
        "plugin_id": snapshot.pin.plugin_id,
        "version": snapshot.pin.version,
        "manifest_digest": snapshot.pin.manifest_digest,
        "binding_digest": snapshot.binding_digest,
        "heads": dict(snapshot.expected_heads),
        "history": authority_history(store, snapshot.expected_heads),
    }


def pending_facts(tasks, configuration, produced):
    task = tasks.get_task(configuration["task_id"])
    require(task is not None and task.state is TaskState.WAITING_APPROVAL,
            "rejected_attempt_changed_waiting_task")
    effect_events = tasks.store.verify_stream("effect:" + produced["effect_id"])
    require(len(effect_events) == 1 and effect_events[0].event_type == "effect.intent_recorded",
            "rejected_attempt_created_execution_authority")
    task_events = tasks.store.verify_stream(tasks.stream_id(task.task_id))
    require(not any(event.event_type == "workspace.worker_claimed" for event in task_events),
            "rejected_attempt_claimed_worker")
    workspace = WorkspaceSpec.from_dict(configuration["workspace"])
    require((workspace.root / "addition.py").read_text(encoding="utf-8") == BEFORE,
            "rejected_attempt_changed_source")
    return {"task_head": task_events[-1].event_hash,
            "effect_head": effect_events[-1].event_hash, "effect_events": len(effect_events)}


def reopen(tasks, capabilities, configuration):
    directory = Path(configuration["directory"])
    return WorkspaceReviewRecovery.reopen(
        tasks, WorkspaceReviewStore(directory / "workspace-reviews"),
        configuration["task_id"], capabilities=capabilities,
        expected_workspace=WorkspaceSpec.from_dict(configuration["workspace"]),
        hermes_root=Path(configuration["hermes_root"]),
        python_executable=Path(configuration["python"]), timeout_seconds=30,
    )


def verify_authenticated_decision(store, produced, restored):
    events = store.verify_stream(ApprovalInbox.stream_id(produced["review_id"]))
    require(len(events) == 2 and events[-1].event_type == "approval.authenticated_decision",
            "original_authenticated_receipt_missing")
    receipt = events[-1].payload
    require(content_digest(receipt) == produced["receipt_digest"]
            and receipt["decision_id"] == produced["decision_id"]
            and receipt["owner_id"] == OWNER
            and receipt["action_digest"] == restored.proposal.action.action_digest
            and receipt["request_id"] == restored.approval.request_id,
            "original_authenticated_receipt_changed")
    require(restored.decision_recorded and restored.approval.status is ApprovalStatus.APPROVED
            and restored.approval.user_id == restored.approval.decided_by == OWNER,
            "original_service_did_not_restore_authenticated_decision")
    for reference in receipt["source_events"]:
        source = [event for event in store.verify_stream(reference["stream_id"])
                  if event.event_id == reference["event_id"]]
        require(len(source) == 1 and source[0].event_type == reference["event_type"]
                and content_digest(source[0].payload) == reference["payload_digest"],
                "authenticated_source_decision_reference_changed")


def produce(configuration):
    directory = Path(configuration["directory"])
    workspace = WorkspaceSpec.from_dict(configuration["workspace"])
    store, credentials = open_credentials(directory)
    try:
        capabilities = registry(store, directory)
        manifest = workspace.manifest
        capabilities.review(manifest, approval=approval("sha256:" + manifest.digest, "initial"))
        capabilities.pin(configuration["session_id"], manifest)
        admission = snapshot_data(capabilities, store, configuration)
        tasks = TaskOrchestrator(store)
        client = WorkspaceWorkerClient(WorkspaceWorkerConfig(
            Path(configuration["hermes_root"]), Path(configuration["python"]), workspace, 30,
        ), session_id=configuration["session_id"])
        service = WorkspaceTaskService(
            tasks, client, capabilities,
            review_store=WorkspaceReviewStore(directory / "workspace-reviews"),
        )
        tasks.create_task(user_id=OWNER, goal="Recover an exact reviewed edit without new admission",
                          harness=HARNESS, task_id=configuration["task_id"])
        proposal = service.prepare(
            configuration["task_id"], harness=HARNESS, path="addition.py", replacement=AFTER,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
        )
        require(proposal.action.admission_digest == admission["binding_digest"],
                "prepared_action_did_not_bind_admission_generation")
        grant = credentials.issue(OWNER, ttl_seconds=900)
        inbox = ApprovalInbox(
            store, credentials, DeliveryArtifactStore(directory / "approval-reviews"),
            {"workspace": WorkspaceApprovalAdapter(service)},
        )
        review_id = inbox.register("workspace", proposal.task_id)
        principal = credentials.authenticate(grant.token)
        view = inbox.get_review(principal, review_id)
        require(view["status"] == "pending", "original_review_not_pending")
        decided = inbox.record_decision(
            principal, review_id, request_id=view["request_id"],
            action_digest=view["action_digest"], review_digest=view["review_digest"],
            decision="approved",
        )
        restored = WorkspaceReviewRecovery(service).restore(proposal.task_id)
        result = {
            "pid": os.getpid(), "task_id": proposal.task_id,
            "effect_id": proposal.action.effect_id, "action_digest": proposal.action.action_digest,
            "admission_digest": proposal.action.admission_digest,
            "artifact_digest": restored.artifact_digest, "admission": admission,
            "review_id": review_id, "decision_id": decided["receipt"]["decision_id"],
            "receipt_digest": content_digest(decided["receipt"]),
        }
        verify_authenticated_decision(store, result, restored)
        pending_facts(tasks, configuration, result)
        require(snapshot_data(capabilities, store, configuration) == admission,
                "preparing_action_changed_capability_admission")
        secrets = (grant.token, hashlib.sha256(grant.token.encode("ascii")).hexdigest())
        for path in (directory / "ledger.sqlite", directory / "ledger.sqlite-wal"):
            if path.exists():
                raw = path.read_bytes()
                require(all(secret.encode("ascii") not in raw for secret in secrets),
                        "credential_material_entered_ledger")
        require(all(secret not in json.dumps(result) for secret in secrets),
                "credential_material_entered_report")
        return result
    finally:
        store.close()


def consume(configuration, *, execute):
    directory = Path(configuration["directory"])
    produced = configuration["produced"]
    store, _ = open_credentials(directory)
    try:
        capabilities = registry(store, directory, read_only=True)
        tasks = TaskOrchestrator(store)
        initial = pending_facts(tasks, configuration, produced)
        history = authority_history(store, produced["admission"]["heads"])
        if not execute:
            def attempt():
                recovery = reopen(tasks, capabilities, configuration)
                restored = recovery.restore(configuration["task_id"])
                recovery.service.execute(restored.proposal, restored.approval)

            reason = rejected(attempt, "obsolete_admission_restored_or_executed")
            require(pending_facts(tasks, configuration, produced) == initial,
                    "rejection_changed_original_task_history")
            require(authority_history(store, produced["admission"]["heads"]) == history,
                    "consumer_changed_authority_after_rejection")
            return {"pid": os.getpid(), "rejection_type": reason,
                    "authority_history_unchanged": True, "unpermitted_task_unchanged": True}

        require(snapshot_data(capabilities, store, configuration) == produced["admission"],
                "fresh_consumer_did_not_restore_original_admission")
        recovery = reopen(tasks, capabilities, configuration)
        restored = recovery.restore(configuration["task_id"])
        require(restored.artifact_digest == produced["artifact_digest"]
                and restored.proposal.action.action_digest == produced["action_digest"]
                and restored.proposal.action.admission_digest == produced["admission_digest"],
                "fresh_consumer_changed_original_action")
        verify_authenticated_decision(store, produced, restored)
        require(pending_facts(tasks, configuration, produced) == initial,
                "recovery_dispatched_or_changed_original_task")
        result = recovery.service.execute(restored.proposal, restored.approval)
        require(result.status == "applied" and result.task.state is TaskState.COMPLETED,
                "real_hermes_worker_did_not_apply_change")
        workspace = WorkspaceSpec.from_dict(configuration["workspace"])
        require((workspace.root / "addition.py").read_text(encoding="utf-8") == AFTER,
                "real_worker_changed_unexpected_content")
        events = store.verify_stream(restored.proposal.action.stream_id)
        require(sum(event.event_type == "effect.permit_issued" for event in events) == 1
                and sum(event.event_type == "effect.dispatch_started" for event in events) == 1,
                "original_admission_did_not_produce_one_dispatch")
        effect = EffectCoordinator(store).get(restored.proposal.action.stream_id, produced["effect_id"])
        require(effect is not None and effect.status is EffectStatus.SUCCEEDED,
                "real_worker_outcome_not_settled")
        rejected(lambda: recovery.service.execute(restored.proposal, restored.approval),
                 "completed_action_replayed_after_durable_recovery")
        require(snapshot_data(capabilities, store, configuration) == produced["admission"],
                "consumer_execution_reissued_capability_authority")
        return {"pid": os.getpid(), "task_state": result.task.state.value,
                "effect_state": effect.status.value, "durable_dispatches": 1,
                "authority_history_unchanged": True,
                "authenticated_action_receipt_verified": True,
                "checks": ["fresh_process_restores_exact_grant_and_session_pin",
                           "recovery_and_execution_do_not_append_admission_events",
                           "original_authenticated_action_decision_consumed",
                           "real_hermes_edit_consumes_one_permit",
                           "completed_action_does_not_replay"]}
    finally:
        store.close()


def administer(configuration, mode):
    directory = Path(configuration["directory"])
    workspace = WorkspaceSpec.from_dict(configuration["workspace"])
    produced = configuration["produced"]
    store, _ = open_credentials(directory)
    try:
        capabilities = registry(store, directory)
        manifest = workspace.manifest
        session = configuration["session_id"]
        checks = []
        if mode in {"revoke", "regrant"}:
            capabilities.revoke(manifest, request_id="capability-probe:revoke", reason_code="owner_revoked")
            if mode == "regrant":
                capabilities.review(manifest, approval=approval("sha256:" + manifest.digest, "regrant"))
                rejected(lambda: capabilities.require_pin(session, manifest.plugin_id),
                         "same_digest_regrant_revived_old_pin")
                checks.append("same_digest_regrant_does_not_revive_old_pin")
        elif mode == "migrate":
            target = replace(manifest, version=manifest.version + ".next")
            rejected(lambda: capabilities.pin(session, target), "unreviewed_manifest_was_pinned")
            capabilities.review(target, approval=approval("sha256:" + target.digest, "new-version"))
            require(snapshot_data(capabilities, store, configuration) == produced["admission"],
                    "review_of_new_version_implicitly_migrated_session")
            rejected(lambda: capabilities.pin(session, target), "new_version_implicitly_replaced_pin")
            rejected(lambda: capabilities.migrate_pin(
                session, target, approval=approval("sha256:" + target.digest, "wrong-migration"),
            ), "bare_manifest_approval_authorized_migration")
            digest = capabilities.migration_digest(session, target)
            capabilities.migrate_pin(session, target, approval=approval(digest, "migration"))
            checks.extend(["unreviewed_manifest_cannot_be_pinned",
                           "new_version_review_does_not_migrate_existing_session",
                           "migration_requires_exact_old_pin_and_target_grant_binding"])
        elif mode == "repin":
            digest = capabilities.migration_digest(session, manifest)
            capabilities.migrate_pin(session, manifest, approval=approval(digest, "same-digest-migration"))
            current = snapshot_data(capabilities, store, configuration)
            require(current["manifest_digest"] == produced["admission"]["manifest_digest"]
                    and current["binding_digest"] != produced["admission_digest"],
                    "explicit_repin_failed_to_change_admission_generation")
            checks.append("explicit_same_digest_repin_has_new_admission_generation")
        else:
            raise ProbeFailure("invalid_administration_stage")
        return {"pid": os.getpid(), "checks": checks}
    finally:
        store.close()


def watch_revocation(configuration):
    directory = Path(configuration["directory"])
    produced = configuration["produced"]
    workspace = WorkspaceSpec.from_dict(configuration["workspace"])
    store, _ = open_credentials(directory)
    try:
        capabilities = registry(store, directory, read_only=True)
        require(snapshot_data(capabilities, store, configuration) == produced["admission"],
                "resident_registry_did_not_read_original_admission")
        tasks = TaskOrchestrator(store)
        recovery = reopen(tasks, capabilities, configuration)
        restored = recovery.restore(configuration["task_id"])
        before = pending_facts(tasks, configuration, produced)
        revoked = run_stage("revoke", configuration)
        require(revoked["pid"] != os.getpid(), "revocation_did_not_use_independent_process")
        rejected(lambda: capabilities.require_pin(configuration["session_id"], workspace.manifest.plugin_id),
                 "resident_registry_cached_revoked_authority")
        rejected(lambda: snapshot_data(capabilities, store, configuration),
                 "resident_registry_returned_revoked_admission_snapshot")
        history = authority_history(store, produced["admission"]["heads"])
        rejected(lambda: recovery.service.execute(restored.proposal, restored.approval),
                 "preclaim_revocation_allowed_existing_service_execution")
        require(pending_facts(tasks, configuration, produced) == before
                and authority_history(store, produced["admission"]["heads"]) == history,
                "revoked_existing_service_changed_source_or_authority")
        return {"pid": os.getpid(), "revoker_pid": revoked["pid"],
                "authority_history_unchanged_after_revocation": True,
                "checks": ["resident_registry_observes_independent_process_revocation",
                           "existing_restored_service_rejects_revocation_before_claim"]}
    finally:
        store.close()


def missing_pin(configuration):
    directory = Path(configuration["directory"])
    workspace = WorkspaceSpec.from_dict(configuration["workspace"])
    produced = configuration["produced"]
    store, _ = open_credentials(directory)
    try:
        capabilities = registry(store, directory, read_only=True)
        history = authority_history(store, produced["admission"]["heads"])
        session = "registry-worker:" + str(uuid4())
        require(capabilities.get_pin(session, workspace.manifest.plugin_id) is None,
                "new_session_inherited_another_session_pin")
        rejected(lambda: capabilities.admission_snapshot(session, workspace.manifest.plugin_id, owner_id=OWNER),
                 "missing_session_pin_was_implicitly_created")
        tasks = TaskOrchestrator(store)
        task_id = str(uuid4())
        tasks.create_task(user_id=OWNER, goal="A missing session pin cannot start work",
                          harness=HARNESS, task_id=task_id)
        client = WorkspaceWorkerClient(WorkspaceWorkerConfig(
            Path(configuration["hermes_root"]), Path(configuration["python"]), workspace, 30,
        ), session_id=session)
        service = WorkspaceTaskService(
            tasks, client, capabilities,
            review_store=WorkspaceReviewStore(directory / "workspace-reviews"),
        )
        rejected(lambda: service.prepare(
            task_id, harness=HARNESS, path="addition.py", replacement=AFTER,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
        ), "missing_pin_prepared_a_workspace_action")
        require(len(store.verify_stream(tasks.stream_id(task_id))) == 1
                and tasks.get_task(task_id).state is TaskState.CREATED
                and capabilities.get_pin(session, workspace.manifest.plugin_id) is None
                and authority_history(store, produced["admission"]["heads"]) == history,
                "missing_pin_rejection_synthesized_admission_or_preparation")
        pending_facts(tasks, configuration, produced)
        return {"pid": os.getpid(), "checks": ["missing_session_pin_cannot_prepare_or_self_admit"]}
    finally:
        store.close()


def child_stage(stage, configuration):
    with observed_worker_calls() as calls:
        if stage == "produce":
            result = produce(configuration)
        elif stage in {"consume", "reject"}:
            result = consume(configuration, execute=stage == "consume")
        elif stage == "watch-revoke":
            result = watch_revocation(configuration)
        elif stage == "missing-pin":
            result = missing_pin(configuration)
        else:
            result = administer(configuration, stage)
        require(len(calls) == int(stage == "consume"), "unexpected_worker_invocation_count")
        return {"status": "passed", "stage": stage, **result, "worker_invocations": len(calls)}


def run_stage(stage, configuration):
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(Path(__file__).absolute()), "--child", stage],
            input=json.dumps(configuration), text=True, capture_output=True, timeout=90,
            env={"PATH": os.defpath, "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"},
        )
    except subprocess.TimeoutExpired:
        raise ProbeFailure("child_stage_timed_out") from None
    require(len(result.stdout.encode("utf-8")) <= 64 * 1024, "child_report_exceeded_limit")
    try:
        report = json.loads(result.stdout)
    except (ValueError, TypeError):
        raise ProbeFailure("invalid_child_report") from None
    if result.returncode != 0 or report.get("status") != "passed":
        code = report.get("code", "child_stage_failed")
        raise ProbeFailure(stage + ":" + code)
    return report


def run_probe(hermes_root, python_executable):
    sha = verify_hermes_checkout(hermes_root)
    scenarios = []
    for name in ("fresh-process", "revocation", "migration", "same-digest-regrant", "missing-pin"):
        with tempfile.TemporaryDirectory(prefix="aetheros-capability-probe-") as temporary:
            directory = Path(temporary)
            project = directory / "workspace"
            project.mkdir(mode=0o700)
            (project / "addition.py").write_text(BEFORE, encoding="utf-8")
            workspace = WorkspaceSpec(project, ("addition.py",), "capability-" + name)
            configuration = {
                "directory": str(directory), "workspace": workspace.to_dict(),
                "hermes_root": str(hermes_root), "python": str(python_executable),
                "task_id": str(uuid4()), "session_id": "registry-worker:" + str(uuid4()),
            }
            produced = run_stage("produce", configuration)
            configuration["produced"] = produced
            stages, checks = [], []
            if name == "fresh-process":
                stages.append(run_stage("consume", configuration))
                checks.extend(stages[-1]["checks"])
            elif name == "revocation":
                stages.append(run_stage("watch-revoke", configuration))
                checks.extend(stages[-1]["checks"])
                stages.append(run_stage("reject", configuration))
                checks.append("fresh_consumer_cannot_reauthorize_revoked_pin")
            elif name == "migration":
                stages.append(run_stage("migrate", configuration))
                checks.extend(stages[-1]["checks"])
                stages.append(run_stage("reject", configuration))
                checks.append("version_migration_invalidates_original_prepared_action")
            elif name == "same-digest-regrant":
                stages.append(run_stage("regrant", configuration))
                checks.extend(stages[-1]["checks"])
                stages.append(run_stage("reject", configuration))
                stages.append(run_stage("repin", configuration))
                checks.extend(stages[-1]["checks"])
                stages.append(run_stage("reject", configuration))
                checks.append("same_digest_repin_cannot_revive_original_prepared_action")
            else:
                stages.append(run_stage("missing-pin", configuration))
                checks.extend(stages[-1]["checks"])
            pids = [os.getpid(), produced["pid"], *(stage["pid"] for stage in stages)]
            pids.extend(stage["revoker_pid"] for stage in stages if "revoker_pid" in stage)
            require(len(set(pids)) == len(pids), "scenario_reused_host_process")
            scenarios.append({"scenario": name, "producer": produced, "stages": stages,
                              "checks": checks})
    checks = ["exact_pinned_hermes_source"] + [check for case in scenarios for check in case["checks"]]
    require(len(checks) == len(set(checks)), "duplicate_probe_check_identity")
    invocations = sum(stage["worker_invocations"] for case in scenarios for stage in case["stages"])
    require(invocations == 1, "probe_did_not_execute_exactly_one_real_worker")
    return {
        "version": 1, "status": "passed", "checks_passed": len(checks), "checks": checks,
        "scope": "durable workspace capability admission across independent host processes",
        "hermes_commit": sha, "python_version": sys.version.split()[0], "parent_pid": os.getpid(),
        "capability_decision_boundary": "trusted_host_receipts",
        "action_decision_boundary": "in_process_credential_and_inbox",
        "http_approval_exercised": False, "synthetic_workspace": True,
        "worker_invocations": invocations, "consumer_admission_mutations": 0,
        "revocation_boundary": "before workspace claim and permit consumption",
        "inflight_revocation_cancellation_claimed": False, "scenarios": scenarios,
        "credential_values_in_report": False, "live_provider_calls": 0, "model_calls": 0,
        "real_github_writes": 0, "docker_invocations": 0, "full_hermes_suite_run": False,
        "observed_at": datetime.now(timezone.utc).isoformat(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hermes-root", type=Path, default=ROOT / "vendor" / "hermes")
    parser.add_argument("--python", type=Path, default=Path(sys.executable))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--child", choices=(
        "produce", "consume", "reject", "watch-revoke", "revoke", "migrate", "regrant", "repin", "missing-pin",
    ), help=argparse.SUPPRESS)
    arguments = parser.parse_args()
    try:
        report = (child_stage(arguments.child, json.load(sys.stdin)) if arguments.child else
                  run_probe(arguments.hermes_root.expanduser().resolve(),
                            arguments.python.expanduser().absolute()))
    except Exception as error:
        report = {"version": 1, "status": "failed", "error_type": type(error).__name__,
                  "code": str(error) if isinstance(error, ProbeFailure) else "capability_probe_failed"}
    serialized = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if arguments.output:
        arguments.output.parent.mkdir(parents=True, exist_ok=True)
        arguments.output.write_text(serialized, encoding="utf-8")
    print(serialized, end="")
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
