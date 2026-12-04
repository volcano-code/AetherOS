"""Operational recovery fences workers without inferring outcomes or replaying."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.capabilities import CapabilityRegistry
from aetheros.effects import EffectCoordinator, EffectStatus, EffectTransitionError
from aetheros.effects.gateway import content_digest
from aetheros.harness import HarnessSpec
from aetheros.ledger import ConcurrentAppendError, SQLiteEventStore
from aetheros.ledger.models import build_event, canonical_json
from aetheros.security.approval import ApprovalRequest, decide
from aetheros.tasks import TaskOrchestrator, TaskState
from aetheros.tasks.orchestrator import TaskExecutionError, TaskExecutionUnknown
from aetheros.tasks.workspace import WorkspaceTaskService
from aetheros.tasks.workspace_execution_recovery import WorkspaceExecutionRecovery
from aetheros.tasks.workspace_lease import LeaseScope, LeaseStatus, WorkspaceLeaseError
from aetheros.tasks.workspace_review_store import WorkspaceReviewStore
from aetheros.workspaces.fencing import WorkspaceFenceBusy, WorkspaceFenceError
from aetheros.workspaces.files import ScopedWorkspace, WorkspaceSpec

BEFORE = "PRIVATE_RECOVERY_BEFORE_82379\n"
AFTER = "PRIVATE_RECOVERY_AFTER_91204\n"


class Clock:
    def __init__(self):
        self.now = datetime.now(timezone.utc)

    def __call__(self):
        return self.now

    def expire(self):
        self.now += timedelta(seconds=31)


class UninvokedClient:
    def __init__(self, workspace):
        self.workspace = workspace
        self.session_id = "registry-worker:" + str(uuid4())

    def invoke(self, *args, **kwargs):
        raise AssertionError("operational recovery must not invoke a worker")


class WorkspaceExecutionRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.root = self.base / "workspace"
        self.root.mkdir()
        self.path = self.root / "note.txt"
        self.path.write_text(BEFORE)
        self.workspace = WorkspaceSpec(self.root, ("note.txt",), "operational-recovery")
        self.client = UninvokedClient(self.workspace)
        self.store = SQLiteEventStore(self.base / "ledger.sqlite")
        self.addCleanup(self.store.close)
        self.tasks = TaskOrchestrator(self.store)
        self.artifacts = WorkspaceReviewStore(self.base / "reviews")
        self.clock = Clock()
        capabilities = CapabilityRegistry()
        digest = "sha256:" + self.workspace.manifest.digest
        capabilities.review(self.workspace.manifest, approval=decide(
            ApprovalRequest("host-capability", "owner", digest),
            actor_id="owner", action_digest=digest, approve=True,
        ))
        capabilities.pin(self.client.session_id, self.workspace.manifest)
        self.service = WorkspaceTaskService(
            self.tasks, self.client, capabilities, review_store=self.artifacts, clock=self.clock,
        )
        self.harness = HarnessSpec("operational-recovery", "Review a bounded file edit.")
        self.tasks.create_task(user_id="owner", goal="Edit a note", harness=self.harness, task_id="task-recover")
        self.proposal = self.service.prepare(
            "task-recover", harness=self.harness, path="note.txt", replacement=AFTER,
            expires_at=self.clock.now + timedelta(minutes=5),
        )
        self.action = self.proposal.action
        self.effects = EffectCoordinator(self.store)
        self.recovery = WorkspaceExecutionRecovery(
            self.tasks, self.artifacts, workspace=self.workspace, clock=self.clock,
        )
        self.fences = self.service.fences
        self.leases = self.service.leases
        self.approval = decide(
            self.proposal.approval_request, actor_id="owner",
            action_digest=self.action.action_digest, approve=True,
        )

    def claim(self, *, activate=True):
        task, events, effect_head = self.service._review_snapshot(self.proposal)
        scope = LeaseScope(task.task_id, self.action.scope.execution_id, self.action.effect_id,
                           self.action.action_digest, self.workspace.digest)
        plan = self.leases.plan_acquire(scope, owner_id=self.service.owner_id)
        self.lease = plan.lease
        self.token = self.fences.new_token(
            self.workspace, effect_id=self.action.effect_id, action_digest=self.action.action_digest,
            arguments_digest=content_digest(self.action.arguments),
            owner_id=self.lease.owner_id, epoch=self.lease.epoch,
        )
        self.store.append_batch((
            self.service._decision_event(self.proposal, self.approval, events),
            self.service._state_event(task, TaskState.RUNNING),
            plan.event,
            self.service._event(task.task_id, "workspace.worker_claimed", {
                "task_id": task.task_id, "execution_id": self.action.scope.execution_id,
                "effect_id": self.action.effect_id, "owner_id": self.lease.owner_id,
                "epoch": self.lease.epoch, "workspace_digest": self.workspace.digest,
                "fence": self.token.to_dict(), "fence_digest": self.token.digest,
            }),
        ), expected_heads={
            "task:task-recover": events[-1].event_hash, self.action.stream_id: effect_head,
            **plan.expected_heads,
        })
        if activate:
            self.fences.issue(self.token, self.workspace)

    def permit(self):
        gateway = self.service._gateway(self.action)
        self.permit_receipt = gateway.issue_permit(self.action, self.approval)

    def dispatch(self):
        self.permit()
        self.effects.begin_dispatch(
            stream_id=self.action.stream_id, effect_id=self.action.effect_id,
            action_digest=self.action.action_digest, permit_id=self.permit_receipt.permit_id,
            dispatcher_id=self.tasks.actor_id,
        )

    def write(self):
        result = ScopedWorkspace(self.workspace).apply(self.action.copy_arguments(), fence=self.token)
        self.assertEqual(result["status"], "applied")

    def effect(self):
        return self.effects.get(self.action.stream_id, self.action.effect_id)

    def events(self):
        return self.store.verify_stream("task:task-recover")

    def test_fresh_active_lease_refuses_recovery_without_revoking_the_gate(self):
        self.claim()
        before = self.events()
        with self.assertRaises(WorkspaceLeaseError):
            self.recovery.recover("task-recover")
        self.assertEqual(self.events(), before)
        self.fences.assert_live(self.token, self.workspace, arguments_digest=self.token.arguments_digest)
        self.assertEqual(self.leases.read(self.workspace.digest).status, LeaseStatus.ACTIVE)
        self.assertEqual(self.path.read_text(), BEFORE)

    def test_unissued_claim_is_tombstoned_and_never_activated_after_recovery(self):
        self.claim(activate=False)
        self.clock.expire()
        report = self.recovery.recover("task-recover")
        self.assertEqual(report.task.state, TaskState.FAILED)
        self.assertEqual(report.effect_status, EffectStatus.INTENT_RECORDED)
        self.assertEqual(report.observation, "before")
        self.assertFalse(report.reconciliation_required)
        self.assertEqual(self.leases.read(self.workspace.digest).status, LeaseStatus.REVOKED)
        with self.assertRaises(WorkspaceFenceError):
            self.fences.issue(self.token, self.workspace)
        self.assertEqual(sum(e.event_type == "effect.dispatch_started" for e in self.store.verify_stream(self.action.stream_id)), 0)
        before = self.events()
        self.assertEqual(self.recovery.recover("task-recover"), report)
        self.assertEqual(self.events(), before)

    def test_permitted_but_undispatched_effect_is_failed_without_dispatch_or_settlement(self):
        self.claim()
        self.permit()
        self.clock.expire()
        report = self.recovery.recover("task-recover")
        self.assertEqual(report.effect_status, EffectStatus.PERMITTED)
        self.assertEqual(report.task.state, TaskState.FAILED)
        self.assertFalse(report.reconciliation_required)
        self.assertEqual(self.path.read_text(), BEFORE)
        self.assertEqual([e.event_type for e in self.store.verify_stream(self.action.stream_id)],
                         ["effect.intent_recorded", "effect.permit_issued"])

    def test_dispatched_effect_with_before_bytes_stays_unknown_until_explicit_evidence(self):
        self.claim()
        self.dispatch()
        self.clock.expire()
        report = self.recovery.recover("task-recover")
        self.assertEqual(report.observation, "before")
        self.assertEqual(report.effect_status, EffectStatus.UNKNOWN)
        self.assertTrue(report.reconciliation_required)
        self.assertEqual(report.task.state, TaskState.FAILED)
        before = self.events()
        for evidence in ("", "\n", "x" * 513):
            with self.assertRaises(ValueError):
                self.recovery.reconcile("task-recover", outcome="not_applied", evidence_reference=evidence, actor_id="operator")
        self.assertEqual(self.events(), before)
        reconciled = self.recovery.reconcile(
            "task-recover", outcome="not_applied", evidence_reference="audit:independent-check-1", actor_id="operator",
        )
        self.assertEqual(reconciled.effect_status, EffectStatus.RECONCILED_NOT_APPLIED)
        self.assertEqual(reconciled.task.state, TaskState.FAILED)
        self.assertFalse(reconciled.reconciliation_required)
        with self.assertRaises(EffectTransitionError):
            self.permit()

    def test_lost_ack_after_write_preserves_unknown_and_never_replays(self):
        self.claim()
        self.dispatch()
        self.write()
        self.clock.expire()
        report = self.recovery.recover("task-recover")
        self.assertEqual(report.observation, "after")
        self.assertEqual(report.effect_status, EffectStatus.UNKNOWN)
        self.assertTrue(report.reconciliation_required)
        self.assertEqual(self.path.read_text(), AFTER)
        self.assertEqual(self.leases.read(self.workspace.digest).status, LeaseStatus.REVOKED)
        self.assertEqual(sum(e.event_type == "effect.dispatch_started" for e in self.store.verify_stream(self.action.stream_id)), 1)
        payloads = "\n".join(canonical_json(event.payload) for event in self.events())
        self.assertNotIn(BEFORE.strip(), payloads)
        self.assertNotIn(AFTER.strip(), payloads)

    def test_known_durable_success_completes_running_task_without_another_write(self):
        self.claim()
        self.dispatch()
        self.write()
        self.effects.settle(stream_id=self.action.stream_id, effect_id=self.action.effect_id,
                            outcome="succeeded", actor_id=self.tasks.actor_id, result_digest="sha256:" + "d" * 64)
        self.clock.expire()
        report = self.recovery.recover("task-recover")
        self.assertEqual(report.task.state, TaskState.COMPLETED)
        self.assertEqual(report.effect_status, EffectStatus.SUCCEEDED)
        self.assertFalse(report.reconciliation_required)
        self.assertEqual(sum(e.event_type == "execution.completed" for e in self.events()), 1)
        self.assertEqual(self.path.read_text(), AFTER)

    def test_known_durable_failure_fails_running_task_without_reclassifying_effect(self):
        self.claim()
        self.dispatch()
        self.effects.settle(stream_id=self.action.stream_id, effect_id=self.action.effect_id,
                            outcome="failed", actor_id=self.tasks.actor_id)
        self.clock.expire()
        report = self.recovery.recover("task-recover")
        self.assertEqual(report.task.state, TaskState.FAILED)
        self.assertEqual(report.effect_status, EffectStatus.FAILED)
        self.assertEqual(sum(e.event_type == "execution.failed" for e in self.events()), 1)

    def test_existing_unknown_terminal_and_fence_are_not_duplicated_or_overwritten(self):
        self.claim()
        self.dispatch()
        self.effects.mark_unknown(stream_id=self.action.stream_id, effect_id=self.action.effect_id,
                                  actor_id=self.tasks.actor_id, reason_code="lost_ack")
        self.service._fail_owned(self.proposal, self.lease, self.token, uncertain=True)
        old_terminal = [event for event in self.events() if event.event_type == "execution.unknown"]
        self.assertEqual(self.leases.read(self.workspace.digest).status, LeaseStatus.UNKNOWN)
        report = self.recovery.recover("task-recover")
        self.assertEqual(report.effect_status, EffectStatus.UNKNOWN)
        self.assertEqual([event for event in self.events() if event.event_type == "execution.unknown"], old_terminal)
        self.assertEqual(sum(event.event_type == "workspace.execution_fenced" for event in self.events()), 1)

    def test_busy_writer_lock_does_not_claim_successful_fencing_or_change_ledger(self):
        self.claim()
        self.clock.expire()
        before = self.events()
        with ScopedWorkspace(self.workspace)._parent("note.txt"):
            with self.assertRaises(WorkspaceFenceBusy):
                self.recovery.recover("task-recover")
        self.assertEqual(self.events(), before)
        self.assertEqual(self.leases.read(self.workspace.digest).status, LeaseStatus.ACTIVE)
        self.fences.assert_live(self.token, self.workspace, arguments_digest=self.token.arguments_digest)
        self.assertEqual(self.recovery.recover("task-recover").task.state, TaskState.FAILED)

    def test_database_failure_keeps_physical_fence_and_retry_commits_once(self):
        self.claim()
        self.dispatch()
        self.clock.expire()
        task_before = self.events()
        effect_before = self.store.verify_stream(self.action.stream_id)
        lease_before = self.leases.read(self.workspace.digest)

        def fail_after_lease_and_effect(**kwargs):
            if kwargs["event_type"] == "workspace.recovery_observed":
                raise RuntimeError("injected database failure")
            return build_event(**kwargs)

        with patch("aetheros.ledger.store.build_event", side_effect=fail_after_lease_and_effect):
            with self.assertRaises(RuntimeError):
                self.recovery.recover("task-recover")
        self.assertEqual(self.events(), task_before)
        self.assertEqual(self.store.verify_stream(self.action.stream_id), effect_before)
        self.assertEqual(self.leases.read(self.workspace.digest), lease_before)
        self.fences.revocation_digest(self.token, self.workspace)
        with self.assertRaises(WorkspaceFenceError):
            self.fences.issue(self.token, self.workspace)
        report = self.recovery.recover("task-recover")
        self.assertEqual(report.effect_status, EffectStatus.UNKNOWN)
        self.assertEqual(sum(e.event_type == "workspace.recovery_observed" for e in self.events()), 1)

    def test_explicit_reconciliation_works_after_new_epoch_and_is_idempotent(self):
        self.claim()
        self.dispatch()
        self.write()
        self.clock.expire()
        self.recovery.recover("task-recover")
        next_scope = replace(self.lease.scope, task_id="next-task", execution_id="next-execution",
                             effect_id=str(uuid4()), action_digest="sha256:" + "e" * 64)
        next_lease = self.leases.commit(self.leases.plan_acquire(next_scope, owner_id=str(uuid4())))
        result = self.recovery.reconcile(
            "task-recover", outcome="succeeded", evidence_reference="audit:external-result-42", actor_id="operator",
        )
        self.assertEqual(result.effect_status, EffectStatus.RECONCILED_SUCCEEDED)
        self.assertEqual(result.task.state, TaskState.FAILED)
        self.assertEqual(self.leases.read(self.workspace.digest), next_lease)
        heads = self.events(), self.store.verify_stream(self.action.stream_id)
        self.assertEqual(self.recovery.reconcile(
            "task-recover", outcome="succeeded", evidence_reference="audit:external-result-42", actor_id="operator",
        ), result)
        self.assertEqual((self.events(), self.store.verify_stream(self.action.stream_id)), heads)
        with self.assertRaises(TaskExecutionError):
            self.recovery.reconcile("task-recover", outcome="failed", evidence_reference="audit:other", actor_id="operator")
        self.assertEqual(sum(e.event_type == "effect.dispatch_started" for e in self.store.verify_stream(self.action.stream_id)), 1)

    def test_concurrent_settlement_cannot_be_overwritten_by_recovery_snapshot(self):
        self.claim()
        self.dispatch()
        self.write()
        self.clock.expire()
        revoke = self.fences.revoke

        def fence_then_settle(token, workspace):
            digest = revoke(token, workspace)
            with SQLiteEventStore(self.base / "ledger.sqlite") as other:
                EffectCoordinator(other).settle(
                    stream_id=self.action.stream_id, effect_id=self.action.effect_id,
                    outcome="succeeded", actor_id="independent-confirmation",
                )
            return digest

        with patch.object(self.recovery.fences, "revoke", side_effect=fence_then_settle):
            with self.assertRaises(ConcurrentAppendError):
                self.recovery.recover("task-recover")
        self.assertEqual(self.effect().status, EffectStatus.SUCCEEDED)
        self.assertEqual(self.tasks.get_task("task-recover").state, TaskState.RUNNING)
        self.assertEqual(self.leases.read(self.workspace.digest).status, LeaseStatus.ACTIVE)
        self.fences.revocation_digest(self.token, self.workspace)
        report = self.recovery.recover("task-recover")
        self.assertEqual(report.task.state, TaskState.COMPLETED)
        self.assertEqual(report.effect_status, EffectStatus.SUCCEEDED)
        self.assertFalse(any(e.event_type == "effect.unknown" for e in self.store.verify_stream(self.action.stream_id)))

    def test_reconciliation_requires_recorded_and_physical_fencing(self):
        self.claim()
        self.dispatch()
        self.effects.mark_unknown(stream_id=self.action.stream_id, effect_id=self.action.effect_id,
                                  actor_id=self.tasks.actor_id, reason_code="lost_ack")
        self.tasks._mark_unknown("task-recover", self.action.scope.execution_id, None, "lost_ack")
        self.leases.commit(self.leases.plan_mark_unknown(self.lease, reason_code="lost_ack"))
        with self.assertRaisesRegex(TaskExecutionError, "recover"):
            self.recovery.reconcile("task-recover", outcome="succeeded", evidence_reference="audit:1", actor_id="operator")
        self.fences.revoke(self.token, self.workspace)
        with self.assertRaisesRegex(TaskExecutionError, "recover"):
            self.recovery.reconcile("task-recover", outcome="succeeded", evidence_reference="audit:1", actor_id="operator")
        self.recovery.recover("task-recover")
        (self.fences.root / (self.token.effect_id + ".json")).unlink()
        before = self.events()
        with self.assertRaises(WorkspaceFenceError):
            self.recovery.reconcile("task-recover", outcome="succeeded", evidence_reference="audit:1", actor_id="operator")
        self.assertEqual(self.events(), before)

    def test_service_lost_ack_requires_recovery_before_operator_reconciliation(self):
        def apply_then_lose_ack(arguments, *, fence, heartbeat):
            heartbeat()
            result = ScopedWorkspace(self.workspace).apply(arguments, fence=fence)
            self.assertEqual(result["status"], "applied")
            raise OSError("injected lost acknowledgement")

        with patch.object(self.client, "invoke", side_effect=apply_then_lose_ack) as invoked:
            with self.assertRaises(TaskExecutionUnknown):
                self.service.execute(self.proposal, self.approval)
            self.assertEqual(invoked.call_count, 1)
        self.assertEqual(self.effect().status, EffectStatus.UNKNOWN)
        self.assertEqual(self.leases.read(self.workspace.digest).status, LeaseStatus.UNKNOWN)
        self.assertEqual(self.path.read_text(), AFTER)
        before = self.events(), self.store.verify_stream(self.action.stream_id)
        with self.assertRaisesRegex(TaskExecutionError, "recover"):
            self.recovery.reconcile(
                "task-recover", outcome="succeeded", evidence_reference="audit:lost-ack", actor_id="operator",
            )
        self.assertEqual((self.events(), self.store.verify_stream(self.action.stream_id)), before)
        recovered = self.recovery.recover("task-recover")
        self.assertTrue(recovered.reconciliation_required)
        self.assertEqual(self.leases.read(self.workspace.digest).status, LeaseStatus.REVOKED)
        reconciled = self.recovery.reconcile(
            "task-recover", outcome="succeeded", evidence_reference="audit:lost-ack", actor_id="operator",
        )
        self.assertEqual(reconciled.effect_status, EffectStatus.RECONCILED_SUCCEEDED)
        self.assertFalse(reconciled.reconciliation_required)
        self.assertEqual(reconciled.task.state, TaskState.FAILED)
        self.assertEqual(self.path.read_text(), AFTER)
        self.assertEqual(sum(e.event_type == "effect.dispatch_started" for e in self.store.verify_stream(self.action.stream_id)), 1)

    def test_noop_edit_observation_both_still_requires_unknown_reconciliation(self):
        task_id = "task-noop"
        self.tasks.create_task(user_id="owner", goal="Review a no-op", harness=self.harness, task_id=task_id)
        proposal = self.service.prepare(
            task_id, harness=self.harness, path="note.txt", replacement=BEFORE,
            expires_at=self.clock.now + timedelta(minutes=5),
        )
        self.assertEqual(proposal.preview.before_digest, proposal.preview.after_digest)
        approval = decide(proposal.approval_request, actor_id="owner",
                          action_digest=proposal.action.action_digest, approve=True)

        def apply_then_lose_ack(arguments, *, fence, heartbeat):
            heartbeat()
            result = ScopedWorkspace(self.workspace).apply(arguments, fence=fence)
            self.assertEqual(result["status"], "applied")
            raise OSError("injected lost no-op acknowledgement")

        with patch.object(self.client, "invoke", side_effect=apply_then_lose_ack):
            with self.assertRaises(TaskExecutionUnknown):
                self.service.execute(proposal, approval)
        report = self.recovery.recover(task_id)
        self.assertEqual(report.observation, "both")
        self.assertEqual(report.current_digest, proposal.preview.before_digest)
        self.assertEqual(report.effect_status, EffectStatus.UNKNOWN)
        self.assertTrue(report.reconciliation_required)
        self.assertEqual(report.task.state, TaskState.FAILED)
        self.assertEqual(self.path.read_text(), BEFORE)

    def test_conflicting_file_is_only_an_observation(self):
        self.claim()
        self.dispatch()
        self.path.write_text("external edit\n")
        self.clock.expire()
        report = self.recovery.recover("task-recover")
        self.assertEqual(report.observation, "conflict")
        self.assertEqual(report.effect_status, EffectStatus.UNKNOWN)
        self.assertTrue(report.reconciliation_required)
        self.assertEqual(self.path.read_text(), "external edit\n")

    def test_missing_file_is_only_an_unavailable_observation(self):
        self.claim()
        self.dispatch()
        self.path.unlink()
        self.clock.expire()
        report = self.recovery.recover("task-recover")
        self.assertEqual(report.observation, "unavailable")
        self.assertIsNone(report.current_digest)
        self.assertEqual(report.effect_status, EffectStatus.UNKNOWN)
        self.assertTrue(report.reconciliation_required)
        self.assertFalse(self.path.exists())

    def test_legacy_running_task_without_worker_claim_is_not_assigned_a_new_identity(self):
        self.service.record_decision(self.proposal, self.approval)
        self.tasks._transition("task-recover", TaskState.RUNNING)
        before = self.events()
        with self.assertRaises(TaskExecutionError):
            self.recovery.recover("task-recover")
        self.assertEqual(self.events(), before)
        self.assertIsNone(self.leases.read(self.workspace.digest))
