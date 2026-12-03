"""Durable workspace workflow failures and fresh-host recovery boundaries.

These tests construct real worker clients but never launch a worker or model.
The separate pinned-Hermes probe exercises the actual registry subprocess.
"""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from aetheros.capabilities import CapabilityAdmissionError, CapabilityRegistry
from aetheros.effects import EffectCoordinator, EffectStatus
from aetheros.effects.gateway import DispatchDenied, DispatchGateway, content_digest
from aetheros.harness import HarnessSpec
from aetheros.integrations.hermes.workspace_client import (
    WorkspaceWorkerClient,
    WorkspaceWorkerConfig,
)
from aetheros.ledger import ConcurrentAppendError, SQLiteEventStore
from aetheros.ledger.models import build_event, canonical_json
from aetheros.security.approval import ApprovalRequest, ApprovalStatus, decide
from aetheros.tasks import TaskOrchestrator, TaskState
from aetheros.tasks.workspace import WorkspaceTaskService
from aetheros.tasks.workspace_recovery import WorkspaceReviewRecovery
from aetheros.tasks.workspace_review_store import WorkspaceReviewStore
from aetheros.workspaces.files import WorkspaceRejected, WorkspaceSpec


class DurableWorkspaceWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.base = Path(self.temporary.name)
        self.root = self.base / "workspace"
        self.root.mkdir()
        (self.root / "note.txt").write_text("before\n", encoding="utf-8")
        self.workspace = WorkspaceSpec(self.root, ("note.txt",), "durable-workflow")
        # This fixture satisfies configuration parsing only. No test invokes it
        # or claims it represents a verified Hermes checkout.
        self.hermes_root = self.base / "fixture-hermes"
        (self.hermes_root / "tools").mkdir(parents=True)
        (self.hermes_root / "tools" / "registry.py").write_text("# never executed\n")
        self.client = WorkspaceWorkerClient(WorkspaceWorkerConfig(
            self.hermes_root, Path(sys.executable), self.workspace,
        ))
        self.capabilities = self.reviewed_capabilities()
        self.capabilities.pin(self.client.session_id, self.workspace.manifest)
        self.database = self.base / "ledger.sqlite"
        self.store = SQLiteEventStore(self.database)
        self.tasks = TaskOrchestrator(self.store)
        self.harness = HarnessSpec("durable-workflow", "review a bounded text edit")
        self.artifacts = WorkspaceReviewStore(self.base / "private-reviews")
        self.service = WorkspaceTaskService(
            self.tasks, self.client, self.capabilities, review_store=self.artifacts,
        )
        self.recovery = WorkspaceReviewRecovery(self.service)
        self.create_task("task")

    def tearDown(self):
        self.store.close()
        self.temporary.cleanup()

    def create_task(self, task_id):
        return self.tasks.create_task(
            user_id="owner", goal="replace the note", harness=self.harness, task_id=task_id,
        )

    def reviewed_capabilities(self, *, approved=True):
        capabilities = CapabilityRegistry()
        self.review_capability(capabilities, approved=approved)
        return capabilities

    def review_capability(self, capabilities, *, approved):
        manifest = self.workspace.manifest
        digest = "sha256:" + manifest.digest
        capabilities.review(manifest, approval=decide(
            ApprovalRequest("host-capability-policy", "operator", digest),
            actor_id="operator", action_digest=digest, approve=approved,
        ))

    def prepare(self, task_id="task"):
        return self.service.prepare(
            task_id, harness=self.harness, path="note.txt", replacement="after\n",
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
        )

    @staticmethod
    def approval(proposal, *, approved=True):
        return decide(
            proposal.approval_request, actor_id="owner",
            action_digest=proposal.action.action_digest, approve=approved,
        )

    def reopen(self, capabilities, *, expected_workspace=None):
        return WorkspaceReviewRecovery.reopen(
            self.tasks, self.artifacts, "task", capabilities=capabilities,
            expected_workspace=expected_workspace or self.workspace,
            hermes_root=self.hermes_root, python_executable=Path(sys.executable),
        )

    def assert_fresh_intent(self, proposal):
        effect = EffectCoordinator(self.store).get(proposal.action.stream_id, proposal.action.effect_id)
        self.assertIsNotNone(effect)
        self.assertEqual(effect.status, EffectStatus.INTENT_RECORDED)

    def test_artifact_save_failure_leaves_created_task_without_execution_or_effect(self):
        original = self.store.verify_stream("task:task")
        captured = []

        def fail_to_persist(proposal, *, workspace):
            captured.append(proposal)
            raise OSError("injected private-volume failure")

        with patch.object(self.artifacts, "save", side_effect=fail_to_persist):
            with self.assertRaises(OSError):
                self.prepare()
        self.assertEqual(self.store.verify_stream("task:task"), original)
        self.assertEqual(self.tasks.get_task("task").state, TaskState.CREATED)
        self.assertEqual(self.store.verify_stream(captured[0].action.stream_id), ())
        self.assertEqual(list(self.artifacts.root.glob("*.json")), [])

    def test_prepare_ledger_failure_leaves_only_unreferenced_artifact(self):
        original = self.store.verify_stream("task:task")

        def fail_after_intent(**kwargs):
            if kwargs["event_type"] == "workspace.review_artifact_saved":
                raise OSError("injected ledger transaction failure")
            return build_event(**kwargs)

        with patch("aetheros.ledger.store.build_event", side_effect=fail_after_intent):
            with self.assertRaises(OSError):
                self.prepare()
        files = list(self.artifacts.root.glob("*.json"))
        self.assertEqual(len(files), 1)
        orphan = self.artifacts.load_record(files[0].stem)
        self.assertEqual(orphan.workspace, self.workspace)
        self.assertEqual(self.store.verify_stream(orphan.proposal.action.stream_id), ())
        self.assertEqual(self.store.verify_stream("task:task"), original)
        self.assertEqual(self.tasks.get_task("task").state, TaskState.CREATED)

    def test_recorded_denial_cannot_be_overwritten_by_approve_execute(self):
        proposal = self.prepare()
        denied = self.approval(proposal, approved=False)
        self.service.record_decision(proposal, denied)
        original = self.store.verify_stream("task:task")
        with patch.object(self.client, "invoke") as invoke:
            with self.assertRaises(DispatchDenied):
                self.service.execute(proposal, self.approval(proposal))
            invoke.assert_not_called()
        self.assertEqual(self.store.verify_stream("task:task"), original)
        self.assertEqual(self.recovery.restore("task").approval, denied)
        self.assert_fresh_intent(proposal)

    def test_wrong_request_id_is_rejected_before_record_or_execute(self):
        proposal = self.prepare()
        wrong = replace(self.approval(proposal), request_id="another-review-request")
        original = self.store.verify_stream("task:task")
        with patch.object(self.client, "invoke") as invoke:
            for action in (self.service.record_decision, self.service.execute):
                with self.subTest(operation=action.__name__):
                    with self.assertRaises(DispatchDenied):
                        action(proposal, wrong)
                    self.assertEqual(self.store.verify_stream("task:task"), original)
            invoke.assert_not_called()
        self.assert_fresh_intent(proposal)

    def test_approve_claim_failure_does_not_commit_a_decision_or_issue_a_permit(self):
        proposal = self.prepare()
        original = self.store.verify_stream("task:task")

        def fail_at_running_claim(**kwargs):
            if (
                kwargs["event_type"] == "task.state_changed"
                and kwargs["payload"].get("to_state") == "running"
            ):
                raise OSError("injected execution claim failure")
            return build_event(**kwargs)

        with patch("aetheros.ledger.store.build_event", side_effect=fail_at_running_claim):
            with patch.object(self.client, "invoke") as invoke:
                with self.assertRaises(OSError):
                    self.service.execute(proposal, self.approval(proposal))
                invoke.assert_not_called()
        self.assertEqual(self.store.verify_stream("task:task"), original)
        self.assertEqual(self.recovery.restore("task").approval.status, ApprovalStatus.PENDING)
        self.assert_fresh_intent(proposal)

    def test_denial_terminal_failure_does_not_commit_partial_decision_or_cancellation(self):
        proposal = self.prepare()
        original = self.store.verify_stream("task:task")

        def fail_at_terminal(**kwargs):
            if kwargs["event_type"] == "execution.failed":
                raise OSError("injected denial settlement failure")
            return build_event(**kwargs)

        with patch("aetheros.ledger.store.build_event", side_effect=fail_at_terminal):
            with patch.object(self.client, "invoke") as invoke:
                with self.assertRaises(OSError):
                    self.service.execute(proposal, self.approval(proposal, approved=False))
                invoke.assert_not_called()
        self.assertEqual(self.store.verify_stream("task:task"), original)
        self.assertEqual(self.tasks.get_task("task").state, TaskState.WAITING_APPROVAL)
        self.assertEqual(self.recovery.restore("task").approval.status, ApprovalStatus.PENDING)
        self.assert_fresh_intent(proposal)

    def test_waiting_task_cannot_restore_permitted_dispatched_or_unknown_effects(self):
        for status in (EffectStatus.PERMITTED, EffectStatus.DISPATCH_STARTED, EffectStatus.UNKNOWN):
            with self.subTest(effect_state=status):
                task_id = "task-" + status.value
                self.create_task(task_id)
                proposal = self.prepare(task_id)
                action = proposal.action
                gateway = DispatchGateway(self.store, action.scope)
                permit = gateway.issue_permit(action, self.approval(proposal))
                if status is not EffectStatus.PERMITTED:
                    gateway.effects.begin_dispatch(
                        stream_id=action.stream_id, effect_id=action.effect_id,
                        action_digest=action.action_digest, permit_id=permit.permit_id,
                        dispatcher_id="host",
                    )
                if status is EffectStatus.UNKNOWN:
                    gateway.effects.mark_unknown(
                        stream_id=action.stream_id, effect_id=action.effect_id,
                        actor_id="host", reason_code="fixture_unconfirmed",
                    )
                self.assertEqual(self.tasks.get_task(task_id).state, TaskState.WAITING_APPROVAL)
                with self.assertRaises(DispatchDenied):
                    self.recovery.restore(task_id)
                self.assertEqual(gateway.effects.get(action.stream_id, action.effect_id).status, status)

    def test_legacy_v1_artifact_is_inspectable_but_never_automatically_upgraded(self):
        encode = self.artifacts._encode

        def legacy_encode(proposal, workspace):
            envelope = json.loads(encode(proposal, workspace))
            envelope["payload"]["version"] = 1
            del envelope["payload"]["workspace"]
            envelope["payload_digest"] = content_digest(envelope["payload"])
            return (canonical_json(envelope) + "\n").encode("utf-8")

        # Simulate the historical producer while committing a valid digest
        # reference, so this tests migration policy rather than hash corruption.
        with patch.object(self.artifacts, "_encode", side_effect=legacy_encode):
            proposal = self.prepare()
        path = self.artifacts.root / (proposal.action.effect_id + ".json")
        original = path.read_bytes()
        self.assertIsNone(self.artifacts.load_record(proposal.action.effect_id).workspace)
        with self.assertRaises(DispatchDenied):
            self.reopen(self.reviewed_capabilities())
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(self.tasks.get_task("task").state, TaskState.WAITING_APPROVAL)

    def test_fresh_client_registry_and_connection_restore_exact_review_without_execution(self):
        proposal = self.prepare()
        approval = self.approval(proposal)
        self.service.record_decision(proposal, approval)
        original_client = self.client
        expected_workspace = WorkspaceSpec.from_dict(self.workspace.to_dict())
        self.store.close()
        self.store = SQLiteEventStore(self.database)
        self.tasks = TaskOrchestrator(self.store)
        self.artifacts = WorkspaceReviewStore(self.base / "private-reviews")
        capabilities = self.reviewed_capabilities()
        self.assertIsNone(capabilities.get_pin(original_client.session_id, "aetheros.workspace"))
        with patch.object(WorkspaceWorkerClient, "invoke") as invoke:
            reopened = self.reopen(capabilities, expected_workspace=expected_workspace)
            review = reopened.restore("task")
            invoke.assert_not_called()
        self.assertIsNot(reopened.service.client, original_client)
        self.assertIsNot(reopened.service.capabilities, self.capabilities)
        self.assertEqual(reopened.service.client.session_id, original_client.session_id)
        self.assertEqual(reopened.service.client.workspace, expected_workspace)
        self.assertEqual(review.proposal, proposal)
        self.assertEqual(review.approval, approval)
        self.assertTrue(review.decision_recorded)
        self.assertEqual((self.root / "note.txt").read_text(), "before\n")
        self.assert_fresh_intent(proposal)

    def test_reopen_never_trusts_an_unreviewed_or_revoked_manifest(self):
        proposal = self.prepare()
        original = self.store.verify_stream("task:task")
        for state in ("unreviewed", "revoked"):
            with self.subTest(capability=state):
                capabilities = CapabilityRegistry()
                if state == "revoked":
                    self.review_capability(capabilities, approved=True)
                    capabilities.pin(self.client.session_id, self.workspace.manifest)
                    self.review_capability(capabilities, approved=False)
                with self.assertRaises(CapabilityAdmissionError):
                    self.reopen(capabilities)
                with self.assertRaises(CapabilityAdmissionError):
                    capabilities.require_pin(self.client.session_id, "aetheros.workspace")
                self.assertEqual(self.store.verify_stream("task:task"), original)
        self.assert_fresh_intent(proposal)

    def test_reopen_preserves_original_inode_and_rejects_a_replacement_root(self):
        proposal = self.prepare()
        expected = WorkspaceSpec.from_dict(self.workspace.to_dict())
        self.root.rename(self.base / "original-workspace")
        self.root.mkdir()
        (self.root / "note.txt").write_text("before\n")
        self.assertNotEqual(self.root.stat().st_ino, expected.root_inode)
        with self.assertRaises(WorkspaceRejected) as rejected:
            self.reopen(self.reviewed_capabilities(), expected_workspace=expected)
        self.assertEqual(rejected.exception.code, "workspace_changed")
        # Recreating host config from the new path must not silently migrate
        # the old reviewed action to that newly captured identity either.
        recaptured = WorkspaceSpec(self.root, ("note.txt",), expected.workspace_id)
        with self.assertRaises(DispatchDenied):
            self.reopen(self.reviewed_capabilities(), expected_workspace=recaptured)
        self.assertEqual(self.artifacts.load_record(proposal.action.effect_id).workspace, expected)
        self.assert_fresh_intent(proposal)

    def test_restore_rejects_snapshot_changed_by_another_connection_during_artifact_read(self):
        proposal = self.prepare()
        denied = self.approval(proposal, approved=False)
        original_load = self.artifacts.load_record
        with SQLiteEventStore(self.database) as other_store:
            other_service = WorkspaceTaskService(
                TaskOrchestrator(other_store), self.client, self.capabilities,
                review_store=WorkspaceReviewStore(self.artifacts.root),
            )

            def read_then_record_decision(*args, **kwargs):
                artifact = original_load(*args, **kwargs)
                other_service.record_decision(proposal, denied)
                return artifact

            with patch.object(self.artifacts, "load_record", side_effect=read_then_record_decision):
                with self.assertRaises(ConcurrentAppendError):
                    self.recovery.restore("task")
        self.assertEqual(self.recovery.restore("task").approval, denied)
        self.assertEqual(self.tasks.get_task("task").state, TaskState.WAITING_APPROVAL)
        self.assert_fresh_intent(proposal)


if __name__ == "__main__":
    unittest.main()
