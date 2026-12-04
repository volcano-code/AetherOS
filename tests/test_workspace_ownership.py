"""Task/lease/fence integration: ownership survives failures without replay."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from aetheros.capabilities import CapabilityRegistry
from aetheros.effects import EffectCoordinator, EffectStatus
from aetheros.harness import HarnessSpec
from aetheros.ledger import SQLiteEventStore
from aetheros.security.approval import ApprovalRequest, decide
from aetheros.tasks import TaskExecutionUnknown, TaskOrchestrator, TaskState
from aetheros.tasks.workspace import WorkspaceTaskService
from aetheros.tasks.workspace_execution_recovery import WorkspaceExecutionRecovery
from aetheros.tasks.workspace_lease import LeaseStatus, WorkspaceLeaseError
from aetheros.tasks.workspace_review_store import WorkspaceReviewStore
from aetheros.workspaces.fencing import WorkspaceFenceError, WorkspaceFenceToken
from aetheros.workspaces.files import ScopedWorkspace, WorkspaceSpec


class Client:
    def __init__(self, workspace):
        self.workspace = workspace
        self.session_id = "registry-worker:ownership-fixture"
        self.before = None
        self.after = None
        self.calls = 0

    def invoke(self, arguments, *, fence, heartbeat=None):
        self.calls += 1
        if self.before:
            self.before(heartbeat)
        result = ScopedWorkspace(self.workspace).apply(arguments, fence=fence)
        if self.after:
            self.after(result)
        return result


class WorkspaceOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / "workspace"
        self.root.mkdir()
        self.path = self.root / "note.txt"
        self.path.write_text("before\n")
        self.workspace = WorkspaceSpec(self.root, ("note.txt",), "ownership")
        self.client = Client(self.workspace)
        self.now = datetime.now(timezone.utc)
        self.store = SQLiteEventStore(self.base / "ledger.sqlite")
        self.tasks = TaskOrchestrator(self.store)
        self.artifacts = WorkspaceReviewStore(self.base / "reviews")
        self.capabilities = CapabilityRegistry()
        manifest_digest = "sha256:" + self.workspace.manifest.digest
        self.capabilities.review(self.workspace.manifest, approval=decide(
            ApprovalRequest("capability", "owner", manifest_digest), actor_id="owner",
            action_digest=manifest_digest, approve=True,
        ))
        self.capabilities.pin(self.client.session_id, self.workspace.manifest)
        self.harness = HarnessSpec("ownership", "Review exact workspace edits.")
        self.service = self.new_service()
        self.tasks.create_task(user_id="owner", goal="edit note", harness=self.harness, task_id="task")
        self.proposal = self.prepare("task", "after\n")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def new_service(self):
        return WorkspaceTaskService(
            self.tasks, self.client, self.capabilities, review_store=self.artifacts,
            clock=lambda: self.now, lease_ttl_seconds=3,
        )

    def prepare(self, task_id, replacement):
        return self.service.prepare(
            task_id, harness=self.harness, path="note.txt", replacement=replacement,
            expires_at=self.now + timedelta(minutes=5),
        )

    def receipt(self, approved=True):
        return decide(self.proposal.approval_request, actor_id="owner",
                      action_digest=self.proposal.action.action_digest, approve=approved)

    def recovery(self):
        return WorkspaceExecutionRecovery(
            self.tasks, self.artifacts, workspace=self.workspace, clock=lambda: self.now,
        )

    def token(self):
        event = next(event for event in self.store.verify_stream("task:task")
                     if event.event_type == "workspace.worker_claimed")
        return WorkspaceFenceToken.from_dict(event.payload["fence"])

    def effect(self):
        action = self.proposal.action
        return EffectCoordinator(self.store).get(action.stream_id, action.effect_id)

    def test_success_closes_gate_before_releasing_ownership_and_advances_next_epoch(self):
        result = self.service.execute(self.proposal, self.receipt())
        self.assertEqual(result.task.state, TaskState.COMPLETED)
        first = self.service.leases.read(self.workspace.digest)
        self.assertEqual(first.status, LeaseStatus.RELEASED)
        token = self.token()
        self.service.fences.revocation_digest(token, self.workspace)
        with self.assertRaises(WorkspaceFenceError):
            self.service.fences.issue(token, self.workspace)
        self.service = self.new_service()
        self.tasks.create_task(user_id="owner", goal="next explicit edit", harness=self.harness,
                               task_id="next")
        next_proposal = self.prepare("next", "third\n")
        next_receipt = decide(next_proposal.approval_request, actor_id="owner",
                              action_digest=next_proposal.action.action_digest, approve=True)
        self.service.execute(next_proposal, next_receipt)
        second = self.service.leases.read(self.workspace.digest)
        self.assertEqual(second.epoch, first.epoch + 1)
        self.assertNotEqual(second.owner_id, first.owner_id)
        self.assertEqual(second.status, LeaseStatus.RELEASED)
        self.assertEqual(self.path.read_text(), "third\n")

    def test_denial_never_creates_a_lease_or_worker_gate(self):
        self.service.execute(self.proposal, self.receipt(False))
        self.assertIsNone(self.service.leases.read(self.workspace.digest))
        self.assertEqual(list(self.service.fences.root.glob("*.json")), [])
        self.assertEqual(self.client.calls, 0)

    def test_heartbeat_renews_same_identity_and_is_durable_before_next_tick(self):
        def tick(heartbeat):
            first = self.service.leases.read(self.workspace.digest)
            for _ in range(2):
                self.now += timedelta(seconds=1.1)
                heartbeat()
                current = self.service.leases.read(self.workspace.digest)
                self.assertTrue(current.same_owner(first))
                self.assertGreater(current.expires_at, first.expires_at)
        self.client.before = tick
        self.service.execute(self.proposal, self.receipt())
        lease = self.service.leases.read(self.workspace.digest)
        events = self.store.verify_stream(lease.stream_id)
        self.assertEqual(sum(event.event_type == "workspace.lease_heartbeat" for event in events), 2)
        self.assertEqual(lease.status, LeaseStatus.RELEASED)

    def test_failed_claim_rolls_back_decision_and_lease_without_activating_gate(self):
        self.store._connection.execute("""
            CREATE TRIGGER reject_claim BEFORE INSERT ON ledger_events
            WHEN NEW.event_type = 'workspace.worker_claimed'
            BEGIN SELECT RAISE(ABORT, 'claim interrupted'); END;
        """)
        with self.assertRaises(sqlite3.IntegrityError):
            self.service.execute(self.proposal, self.receipt())
        self.assertEqual(self.tasks.get_task("task").state, TaskState.WAITING_APPROVAL)
        self.assertIsNone(self.service.leases.read(self.workspace.digest))
        self.assertFalse(any(e.event_type == "workspace.approval_decided"
                             for e in self.store.verify_stream("task:task")))
        self.assertEqual(list(self.service.fences.root.glob("*.json")), [])
        self.assertEqual(self.client.calls, 0)

    def test_late_success_cannot_overwrite_recovery_or_reactivate_old_lease(self):
        recovered = []
        def recover_before_ack(_result):
            self.now += timedelta(seconds=4)
            recovered.append(self.recovery().recover("task"))
        self.client.after = recover_before_ack
        with self.assertRaises(TaskExecutionUnknown):
            self.service.execute(self.proposal, self.receipt())
        self.assertEqual(recovered[0].observation, "after")
        self.assertEqual(self.effect().status, EffectStatus.UNKNOWN)
        self.assertEqual(self.service.leases.read(self.workspace.digest).status, LeaseStatus.REVOKED)
        self.assertEqual(self.tasks.get_task("task").state, TaskState.FAILED)
        self.assertFalse(any(e.event_type == "execution.completed"
                             for e in self.store.verify_stream("task:task")))
        self.assertEqual(self.client.calls, 1)

    def test_expired_claim_before_gate_activation_is_fenced_and_never_launches(self):
        original = self.service.fences.issue
        def delayed_issue(token, workspace):
            self.now += timedelta(seconds=4)
            self.recovery().recover("task")
            return original(token, workspace)
        with patch.object(self.service.fences, "issue", side_effect=delayed_issue):
            with self.assertRaises(TaskExecutionUnknown):
                self.service.execute(self.proposal, self.receipt())
        self.assertEqual(self.client.calls, 0)
        self.assertEqual(self.effect().status, EffectStatus.INTENT_RECORDED)
        self.assertEqual(self.tasks.get_task("task").state, TaskState.FAILED)
        self.service.fences.revocation_digest(self.token(), self.workspace)

    def test_lost_ack_blocks_new_ownership_until_fencing_and_never_replays_same_effect(self):
        def lose_ack(_result):
            raise ConnectionError("ack lost")
        self.client.after = lose_ack
        with self.assertRaises(TaskExecutionUnknown):
            self.service.execute(self.proposal, self.receipt())
        lease = self.service.leases.read(self.workspace.digest)
        self.assertEqual(lease.status, LeaseStatus.UNKNOWN)
        self.assertEqual(self.effect().status, EffectStatus.UNKNOWN)
        self.tasks.create_task(user_id="owner", goal="new edit", harness=self.harness, task_id="next")
        next_proposal = self.prepare("next", "third\n")
        next_receipt = decide(next_proposal.approval_request, actor_id="owner",
                              action_digest=next_proposal.action.action_digest, approve=True)
        with self.assertRaises(WorkspaceLeaseError):
            self.service.execute(next_proposal, next_receipt)
        report = self.recovery().recover("task")
        self.assertTrue(report.reconciliation_required)
        self.assertEqual(report.observation, "after")
        with self.assertRaises(WorkspaceLeaseError):
            self.service.leases.plan_acquire(lease.scope, owner_id=self.service.owner_id)
        self.assertEqual(self.client.calls, 1)

    def test_mutated_result_cannot_publish_task_digest_different_from_settlement(self):
        finish = self.service._finish_owned
        def mutate(proposal, lease, fence, result):
            result["after_digest"] = "0" * 64
            return finish(proposal, lease, fence, result)
        with patch.object(self.service, "_finish_owned", side_effect=mutate):
            with self.assertRaises(TaskExecutionUnknown):
                self.service.execute(self.proposal, self.receipt())
        self.assertEqual(self.effect().status, EffectStatus.SUCCEEDED)
        self.assertEqual(self.tasks.get_task("task").state, TaskState.FAILED)
        self.assertEqual(self.service.leases.read(self.workspace.digest).status, LeaseStatus.UNKNOWN)
        self.assertFalse(any(e.event_type == "execution.completed"
                             for e in self.store.verify_stream("task:task")))

    def test_late_release_cannot_partially_publish_completion(self):
        self.store._connection.execute("""
            CREATE TRIGGER reject_release BEFORE INSERT ON ledger_events
            WHEN NEW.event_type = 'workspace.lease_released'
            BEGIN SELECT RAISE(ABORT, 'release interrupted'); END;
        """)
        with self.assertRaises(TaskExecutionUnknown):
            self.service.execute(self.proposal, self.receipt())
        self.assertEqual(self.effect().status, EffectStatus.SUCCEEDED)
        self.assertEqual(self.tasks.get_task("task").state, TaskState.FAILED)
        self.assertFalse(any(e.event_type == "execution.completed"
                             for e in self.store.verify_stream("task:task")))
        self.service.fences.revocation_digest(self.token(), self.workspace)
        report = self.recovery().recover("task")
        self.assertEqual(report.effect_status, EffectStatus.SUCCEEDED)
        self.assertFalse(report.reconciliation_required)
        self.assertEqual(self.client.calls, 1)


if __name__ == "__main__":
    unittest.main()
