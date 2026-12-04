"""Durable workspace review artifact and decision recovery contracts."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest

from aetheros.capabilities import CapabilityRegistry
from aetheros.effects.gateway import DispatchDenied
from aetheros.harness import HarnessSpec
from aetheros.ledger import SQLiteEventStore
from aetheros.security.approval import ApprovalRequest, decide
from aetheros.tasks import TaskOrchestrator, TaskState
from aetheros.tasks.workspace import WorkspaceTaskService
from aetheros.tasks.workspace_review_store import WorkspaceReviewArtifactError, WorkspaceReviewStore
from aetheros.tasks.workspace_recovery import WorkspaceReviewRecovery
from aetheros.workspaces.files import ScopedWorkspace, WorkspaceSpec


class Client:
    def __init__(self, workspace):
        self.workspace, self.session_id = workspace, "registry-worker:recovery-test"

    def invoke(self, arguments, *, fence, heartbeat=None):
        return ScopedWorkspace(self.workspace).apply(arguments, fence=fence)


class ReviewRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / "workspace"
        self.root.mkdir()
        (self.root / "note.txt").write_text("before\n")
        self.workspace = WorkspaceSpec(self.root, ("note.txt",), "recovery-test")
        self.client = Client(self.workspace)
        self.caps = self.reviewed_capabilities()
        self.caps.pin(self.client.session_id, self.workspace.manifest)
        self.db = self.base / "ledger.sqlite"
        self.store = SQLiteEventStore(self.db)
        self.tasks = TaskOrchestrator(self.store)
        self.harness = HarnessSpec("recovery", "review only")
        self.tasks.create_task(
            user_id="owner", goal="edit note", harness=self.harness, task_id="task-recover"
        )
        self.artifacts = WorkspaceReviewStore(self.base / "private-reviews")
        self.service = WorkspaceTaskService(
            self.tasks, self.client, self.caps, review_store=self.artifacts
        )
        self.recovery = WorkspaceReviewRecovery(self.service, self.artifacts)

    def reviewed_capabilities(self):
        capabilities = CapabilityRegistry()
        manifest = self.workspace.manifest
        digest = "sha256:" + manifest.digest
        capabilities.review(
            manifest,
            approval=decide(
                ApprovalRequest("cap", "owner", digest),
                actor_id="owner",
                action_digest=digest,
                approve=True,
            ),
        )
        return capabilities

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def prepare(self):
        return self.service.prepare(
            "task-recover",
            harness=self.harness,
            path="note.txt",
            replacement="after\n",
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        )

    def restart(self):
        self.store.close()
        self.store = SQLiteEventStore(self.db)
        self.tasks = TaskOrchestrator(self.store)
        self.client = Client(self.workspace)
        self.caps = self.reviewed_capabilities()
        self.caps.pin(self.client.session_id, self.workspace.manifest)
        self.artifacts = WorkspaceReviewStore(self.base / "private-reviews")
        self.service = WorkspaceTaskService(
            self.tasks, self.client, self.caps, review_store=self.artifacts
        )
        self.recovery = WorkspaceReviewRecovery(self.service, self.artifacts)

    def test_restore_exact_review_after_service_and_database_connection_restart(self):
        proposal = self.prepare()
        digest = self.recovery.persist(proposal)
        self.assertEqual(self.tasks.get_task("task-recover").state, TaskState.WAITING_APPROVAL)
        self.assertEqual((self.root / "note.txt").read_text(), "before\n")
        self.restart()
        restored = self.recovery.restore("task-recover")
        self.assertEqual(restored.proposal.action.action_digest, proposal.action.action_digest)
        self.assertEqual(restored.artifact_digest, digest)
        self.assertEqual(restored.approval.status.value, "pending")
        self.assertIn("+after", restored.proposal.preview.unified_diff)

    def test_approved_decision_restores_without_requesting_approval_again(self):
        proposal = self.prepare()
        self.recovery.persist(proposal)
        receipt = decide(
            proposal.approval_request,
            actor_id="owner",
            action_digest=proposal.action.action_digest,
            approve=True,
        )
        self.recovery.record_decision(proposal, receipt)
        self.restart()
        restored = self.recovery.restore("task-recover")
        self.assertEqual(restored.approval.status.value, "approved")
        self.assertEqual(restored.approval.decided_by, "owner")
        self.assertTrue(restored.decision_recorded)

    def test_denied_decision_is_durable(self):
        proposal = self.prepare()
        self.recovery.persist(proposal)
        receipt = decide(
            proposal.approval_request,
            actor_id="owner",
            action_digest=proposal.action.action_digest,
            approve=False,
        )
        self.recovery.record_decision(proposal, receipt)
        self.restart()
        self.assertEqual(self.recovery.restore("task-recover").approval.status.value, "denied")

    def test_artifact_tampering_is_detected(self):
        proposal = self.prepare()
        self.recovery.persist(proposal)
        path = self.artifacts.root / (proposal.action.effect_id + ".json")
        payload = json.loads(path.read_text())
        payload["payload"]["preview"]["unified_diff"] = "forged"
        path.write_text(json.dumps(payload))
        with self.assertRaises(WorkspaceReviewArtifactError):
            self.artifacts.load(proposal.action.effect_id)

    def test_artifact_is_private_and_immutable_per_effect(self):
        proposal = self.prepare()
        self.recovery.persist(proposal)
        path = self.artifacts.root / (proposal.action.effect_id + ".json")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.artifacts.root.stat().st_mode & 0o777, 0o700)
        with self.assertRaises(WorkspaceReviewArtifactError):
            self.artifacts.save(
                replace(proposal, preview=replace(proposal.preview, unified_diff="forged"))
            )

    def test_missing_artifact_fails_closed(self):
        proposal = self.prepare()
        (self.artifacts.root / (proposal.action.effect_id + ".json")).unlink()
        with self.assertRaises(WorkspaceReviewArtifactError):
            self.recovery.restore("task-recover")

    def test_changed_workspace_identity_cannot_restore(self):
        proposal = self.prepare()
        self.recovery.persist(proposal)
        other_root = self.base / "other"
        other_root.mkdir()
        (other_root / "note.txt").write_text("before\n")
        other = WorkspaceSpec(other_root, ("note.txt",), "other")
        other_client = Client(other)
        caps = CapabilityRegistry()
        manifest = other.manifest
        digest = "sha256:" + manifest.digest
        caps.review(
            manifest,
            approval=decide(
                ApprovalRequest("other-cap", "owner", digest),
                actor_id="owner",
                action_digest=digest,
                approve=True,
            ),
        )
        caps.pin(other_client.session_id, manifest)
        other_service = WorkspaceTaskService(
            self.tasks, other_client, caps, review_store=self.artifacts
        )
        with self.assertRaises(DispatchDenied):
            WorkspaceReviewRecovery(other_service, self.artifacts).restore("task-recover")


if __name__ == "__main__":
    unittest.main()
