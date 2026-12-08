"""Workspace and approval integration for owner-scoped durable admission.

Real files, private artifacts, and two SQLite connections are used. The reused
ControlledClient replaces only the subprocess boundary; the pinned-Hermes CI
probe remains the evidence for execution in an actual registry worker.
"""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.approvals.adapters import WorkspaceApprovalAdapter
from aetheros.approvals.credentials import ApprovalCredentials
from aetheros.approvals.models import ApprovalError
from aetheros.approvals.service import ApprovalInbox
from aetheros.capabilities import (
    CapabilityAdmissionError, CapabilityRegistry, DurableCapabilityRegistry,
)
from aetheros.delivery.artifacts import DeliveryArtifactStore
from aetheros.effects import EffectCoordinator, EffectStatus
from aetheros.effects.gateway import DispatchDenied, content_digest
from aetheros.harness import HarnessSpec
from aetheros.ledger import ConcurrentAppendError, SQLiteEventStore
from aetheros.ledger.models import canonical_json
from aetheros.tasks import TaskExecutionError, TaskExecutionUnknown, TaskOrchestrator, TaskState
from aetheros.tasks.workspace import WorkspaceTaskService
from aetheros.tasks.workspace_recovery import WorkspaceReviewRecovery
from aetheros.tasks.workspace_review_store import (
    WorkspaceReviewArtifactError, WorkspaceReviewStore,
)
from aetheros.workspaces.files import WorkspaceSpec
from test_capability_dispatch import approved, interleave_before
from test_workspace_tasks import AFTER, BEFORE, ControlledClient


class DurableCapabilityWorkspaceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.root = self.base / "workspace"
        self.root.mkdir()
        self.path = self.root / "example.py"
        self.path.write_text(BEFORE, encoding="utf-8")
        self.workspace = WorkspaceSpec(self.root, ("example.py",), "durable-capability-tests")
        self.client = ControlledClient(self.workspace)
        self.client.session_id = "registry-worker:" + str(uuid4())
        self.store = SQLiteEventStore(self.base / "ledger.sqlite")
        self.other_store = SQLiteEventStore(self.base / "ledger.sqlite")
        self.addCleanup(self.store.close)
        self.addCleanup(self.other_store.close)
        self.owner = "owner:one"
        self.manifest = self.workspace.manifest
        self.capability_artifacts = DeliveryArtifactStore(self.base / "capability-manifests")
        self.capabilities = DurableCapabilityRegistry(
            self.store, self.capability_artifacts, owner_id=self.owner,
        )
        self.other_capabilities = DurableCapabilityRegistry(
            self.other_store, self.capability_artifacts, owner_id=self.owner,
        )
        self.review(self.manifest)
        self.capabilities.pin(self.client.session_id, self.manifest)
        self.tasks = TaskOrchestrator(self.store)
        self.harness = HarnessSpec("capability-workspace", "Review a bounded text edit.")
        self.task_id = "capability-workspace-task"
        self.tasks.create_task(
            user_id=self.owner, goal="Correct addition", harness=self.harness, task_id=self.task_id,
        )
        self.artifacts = WorkspaceReviewStore(self.base / "workspace-reviews")
        self.service = WorkspaceTaskService(
            self.tasks, self.client, self.capabilities, review_store=self.artifacts,
            owner_id=str(uuid4()),
        )
        # Configuration fixture only; recovery tests never execute this file.
        self.hermes_root = self.base / "fixture-hermes"
        (self.hermes_root / "tools").mkdir(parents=True)
        (self.hermes_root / "tools" / "registry.py").write_text("# never executed\n")

    def review(self, manifest, *, registry=None):
        return (registry or self.capabilities).review(manifest, approval=approved(
            str(uuid4()), self.owner, "sha256:" + manifest.digest,
        ))

    def revoke(self):
        return self.other_capabilities.revoke(self.manifest, request_id=str(uuid4()))

    def migrate(self, manifest):
        digest = self.other_capabilities.migration_digest(self.client.session_id, manifest)
        return self.other_capabilities.migrate_pin(self.client.session_id, manifest, approval=approved(
            str(uuid4()), self.owner, digest,
        ))

    def snapshot(self):
        return self.capabilities.admission_snapshot(
            self.client.session_id, self.manifest.plugin_id, owner_id=self.owner,
        )

    def prepare(self, *, service=None, task_id=None):
        return (service or self.service).prepare(
            task_id or self.task_id, harness=self.harness, path="example.py", replacement=AFTER,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        )

    def approval(self, proposal):
        request = proposal.approval_request
        return approved(request.request_id, self.owner, request.action_digest)

    def effect(self, proposal):
        action = proposal.action
        return EffectCoordinator(self.store).get(action.stream_id, action.effect_id)

    def task_events(self):
        return self.store.verify_stream(self.tasks.stream_id(self.task_id))

    def ledger_rows(self):
        return self.store._connection.execute(
            "SELECT stream_id, event_type, event_hash FROM ledger_events ORDER BY rowid",
        ).fetchall()

    def reopen(self, *, capabilities=None, tasks=None, task_id=None):
        return WorkspaceReviewRecovery.reopen(
            tasks or self.tasks, self.artifacts, task_id or self.task_id,
            capabilities=capabilities or self.capabilities, expected_workspace=self.workspace,
            hermes_root=self.hermes_root, python_executable=Path(sys.executable),
        )

    def inbox(self, proposal):
        credentials = ApprovalCredentials(
            self.store, DeliveryArtifactStore(self.base / "approval-credentials"),
        )
        principal = credentials.authenticate(credentials.issue(self.owner).token)
        inbox = ApprovalInbox(
            self.store, credentials, DeliveryArtifactStore(self.base / "approval-reviews"),
            {"edit": WorkspaceApprovalAdapter(self.service)},
        )
        review_id = inbox.register("edit", proposal.task_id)
        view = inbox.get_review(principal, review_id)
        payload = {key: view[key] for key in ("request_id", "action_digest", "review_digest")}
        return inbox, principal, review_id, payload

    def legacy_proposal(self, *, session_id=None):
        client = ControlledClient(self.workspace)
        client.session_id = session_id or self.client.session_id
        registry = CapabilityRegistry()
        self.review(self.manifest, registry=registry)
        registry.pin(client.session_id, self.manifest)
        service = WorkspaceTaskService(
            self.tasks, client, registry, review_store=self.artifacts,
        )
        task_id = "legacy-task"
        self.tasks.create_task(
            user_id=self.owner, goal="Legacy review", harness=self.harness, task_id=task_id,
        )
        return service, self.prepare(service=service, task_id=task_id)

    def test_revoke_before_prepare_commit_creates_no_execution_or_effect(self):
        original = self.task_events()
        snapshot = self.snapshot()
        with interleave_before(self.store, "workspace.change_prepared", self.revoke) as heads:
            with self.assertRaises(ConcurrentAppendError):
                self.prepare()
        self.assertEqual(len(heads), 1)
        self.assertTrue(snapshot.expected_heads.items() <= heads[0].items())
        self.assertEqual(self.task_events(), original)
        self.assertEqual(self.tasks.get_task(self.task_id).state, TaskState.CREATED)
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.path.read_text(), BEFORE)
        files = list(self.artifacts.root.glob("*.json"))
        self.assertEqual(len(files), 1)
        orphan = self.artifacts.load_record(files[0].stem)
        self.assertIsNone(self.effect(orphan.proposal))

    def test_revoke_before_claim_commits_no_decision_lease_or_worker_claim(self):
        proposal = self.prepare()
        original = self.task_events()
        snapshot = self.snapshot()
        with interleave_before(self.store, "workspace.worker_claimed", self.revoke) as heads:
            with self.assertRaises(ConcurrentAppendError):
                self.service.execute(proposal, self.approval(proposal))
        self.assertEqual(len(heads), 1)
        self.assertTrue(snapshot.expected_heads.items() <= heads[0].items())
        self.assertEqual(self.task_events(), original)
        self.assertEqual(self.tasks.get_task(self.task_id).state, TaskState.WAITING_APPROVAL)
        lease_stream = self.service.leases.stream_id(self.workspace.digest)
        self.assertEqual(self.store.verify_stream(lease_stream), ())
        self.assertEqual(self.effect(proposal).status, EffectStatus.INTENT_RECORDED)
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.path.read_text(), BEFORE)

    def test_task_user_not_process_owner_controls_admission(self):
        proposal = self.prepare()
        self.assertEqual(proposal.action.scope.approver_id, self.owner)
        self.assertNotEqual(self.service.owner_id, self.owner)
        self.tasks.create_task(
            user_id="different-owner", goal="Same workspace", harness=self.harness, task_id="other",
        )
        with self.assertRaises(CapabilityAdmissionError):
            self.prepare(task_id="other")
        self.assertEqual(self.tasks.get_task("other").state, TaskState.CREATED)
        self.assertEqual(self.client.calls, [])

    def test_registry_and_task_service_must_share_the_same_connection(self):
        with self.assertRaises(ValueError):
            WorkspaceTaskService(
                self.tasks, self.client, self.other_capabilities, review_store=self.artifacts,
            )

    def test_capability_authority_cannot_be_placed_inside_editable_workspace(self):
        unsafe = DurableCapabilityRegistry(
            self.store, DeliveryArtifactStore(self.root / "authority"), owner_id=self.owner,
        )
        with self.assertRaises(ValueError):
            WorkspaceTaskService(self.tasks, self.client, unsafe, review_store=self.artifacts)

    def test_reopen_on_fresh_connection_retains_original_pin_and_writes_no_authority(self):
        proposal = self.prepare()
        receipt = self.approval(proposal)
        self.service.record_decision(proposal, receipt)
        before = self.ledger_rows()
        fresh = DurableCapabilityRegistry(
            self.other_store, DeliveryArtifactStore(self.capability_artifacts.root),
            owner_id=self.owner,
        )
        with patch.object(fresh, "pin", side_effect=AssertionError("recovery cannot grant authority")):
            recovery = self.reopen(capabilities=fresh, tasks=TaskOrchestrator(self.other_store))
            restored = recovery.restore(self.task_id)
        self.assertEqual(restored.proposal.action, proposal.action)
        self.assertEqual(restored.approval, receipt)
        self.assertTrue(restored.decision_recorded)
        self.assertEqual(self.ledger_rows(), before)
        self.assertEqual(self.client.calls, [])

    def test_revoked_original_pin_blocks_reopen_without_regranting(self):
        self.prepare()
        self.revoke()
        before = self.ledger_rows()
        with patch.object(self.capabilities, "pin", side_effect=AssertionError("no auto-pin")):
            with self.assertRaises(CapabilityAdmissionError):
                self.reopen()
        self.assertEqual(self.ledger_rows(), before)
        self.assertEqual(self.client.calls, [])

    def test_legacy_review_with_missing_durable_pin_is_not_upgraded_on_reopen(self):
        _, proposal = self.legacy_proposal(session_id="registry-worker:" + str(uuid4()))
        before = self.ledger_rows()
        with patch.object(self.capabilities, "pin", side_effect=AssertionError("no auto-pin")):
            with self.assertRaises(CapabilityAdmissionError):
                self.reopen(task_id=proposal.task_id)
        self.assertEqual(self.ledger_rows(), before)

    def test_legacy_review_with_existing_durable_pin_is_not_upgraded_on_reopen(self):
        _, proposal = self.legacy_proposal()
        before = self.ledger_rows()
        with self.assertRaises(DispatchDenied):
            self.reopen(task_id=proposal.task_id)
        self.assertEqual(self.ledger_rows(), before)

    def test_same_digest_regrant_and_migrate_cannot_execute_or_restore_old_review(self):
        proposal = self.prepare()
        self.revoke()
        self.review(self.manifest, registry=self.other_capabilities)
        with self.assertRaises(CapabilityAdmissionError):
            self.reopen()
        self.migrate(self.manifest)
        with self.assertRaises(DispatchDenied):
            self.reopen()
        with self.assertRaises(DispatchDenied):
            self.service.execute(proposal, self.approval(proposal))
        self.assertEqual(self.tasks.get_task(self.task_id).state, TaskState.WAITING_APPROVAL)
        self.assertEqual(self.effect(proposal).status, EffectStatus.INTENT_RECORDED)
        self.assertEqual(self.client.calls, [])

    def test_a_to_b_to_a_migration_cannot_execute_old_review(self):
        proposal = self.prepare()
        second = replace(self.manifest, version="2")
        self.review(second, registry=self.other_capabilities)
        self.migrate(second)
        self.migrate(self.manifest)
        self.assertEqual(self.snapshot().pin.manifest_digest, self.manifest.digest)
        with self.assertRaises(DispatchDenied):
            self.service.execute(proposal, self.approval(proposal))
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.effect(proposal).status, EffectStatus.INTENT_RECORDED)

    def test_revocation_inside_consumed_worker_does_not_block_truthful_settlement(self):
        proposal = self.prepare()

        def revoke_in_flight():
            self.assertEqual(self.effect(proposal).status, EffectStatus.DISPATCH_STARTED)
            self.revoke()

        self.client.before_invoke = revoke_in_flight
        result = self.service.execute(proposal, self.approval(proposal))
        self.assertEqual(result.status, "applied")
        self.assertEqual(result.task.state, TaskState.COMPLETED)
        self.assertEqual(self.path.read_text(), AFTER)
        self.assertEqual(len(self.client.calls), 1)
        self.assertEqual(self.effect(proposal).status, EffectStatus.SUCCEEDED)

    def test_revoked_in_flight_worker_result_loss_records_unknown_without_replay(self):
        proposal = self.prepare()
        self.client.before_invoke = self.revoke
        self.client.lose_result = True
        with self.assertRaises(TaskExecutionUnknown):
            self.service.execute(proposal, self.approval(proposal))
        self.assertEqual(self.effect(proposal).status, EffectStatus.UNKNOWN)
        self.assertEqual(self.path.read_text(), AFTER)
        self.assertEqual(len(self.client.calls), 1)
        with self.assertRaises(TaskExecutionError):
            self.service.execute(proposal, self.approval(proposal))
        self.assertEqual(len(self.client.calls), 1)

    def test_v3_artifact_round_trip_retains_exact_nonempty_admission(self):
        proposal = self.prepare()
        raw = (self.artifacts.root / (proposal.action.effect_id + ".json")).read_bytes()
        payload = json.loads(raw)["payload"]
        self.assertEqual(payload["version"], 3)
        self.assertEqual(payload["admission_digest"], self.snapshot().binding_digest)
        self.assertRegex(payload["admission_digest"], r"^[0-9a-f]{64}$")
        restored = self.artifacts.load_record(proposal.action.effect_id)
        self.assertEqual(restored.proposal.action, proposal.action)
        self.assertEqual(restored.workspace, self.workspace)

    def test_v3_artifact_refuses_missing_empty_or_null_binding(self):
        proposal = self.prepare()
        raw = (self.artifacts.root / (proposal.action.effect_id + ".json")).read_bytes()
        original = json.loads(raw)["payload"]
        for value in (None, "", "missing"):
            with self.subTest(value=value):
                payload = dict(original)
                if value == "missing":
                    del payload["admission_digest"]
                else:
                    payload["admission_digest"] = value
                envelope = {"payload": payload, "payload_digest": content_digest(payload)}
                forged = (canonical_json(envelope) + "\n").encode()
                with self.assertRaises(WorkspaceReviewArtifactError):
                    WorkspaceReviewStore._decode(forged, proposal.action.effect_id)

    def test_legacy_v1_v2_artifacts_and_review_details_remain_compatible(self):
        service, proposal = self.legacy_proposal()
        raw = (self.artifacts.root / (proposal.action.effect_id + ".json")).read_bytes()
        original = json.loads(raw)["payload"]
        self.assertEqual(original["version"], 2)
        self.assertNotIn("admission_digest", original)
        for version in (1, 2):
            with self.subTest(version=version):
                payload = {**original, "version": version}
                if version == 1:
                    del payload["workspace"]
                envelope = {"payload": payload, "payload_digest": content_digest(payload)}
                compatible = (canonical_json(envelope) + "\n").encode()
                restored = WorkspaceReviewStore._decode(compatible, proposal.action.effect_id)
                self.assertIsNone(restored.proposal.action.admission_digest)
                self.assertEqual(restored.proposal.action.action_digest, proposal.action.action_digest)
        view = WorkspaceApprovalAdapter(service).snapshot(proposal.task_id)
        self.assertNotIn("admission_digest", view.details)

    def test_inbox_and_domain_decision_guards_include_original_capability_heads(self):
        proposal = self.prepare()
        snapshot = self.snapshot()
        adapter = WorkspaceApprovalAdapter(self.service)
        review = adapter.snapshot(self.task_id)
        plan = adapter.plan_decision(review, self.approval(proposal))
        self.assertEqual(review.details["admission_digest"], snapshot.binding_digest)
        self.assertTrue(snapshot.expected_heads.items() <= review.expected_heads.items())
        self.assertTrue(snapshot.expected_heads.items() <= plan.expected_heads.items())

    def test_revoke_before_authenticated_decision_commits_neither_source_nor_receipt(self):
        proposal = self.prepare()
        inbox, principal, review_id, payload = self.inbox(proposal)
        source_before = self.task_events()
        inbox_before = self.store.verify_stream(inbox.stream_id(review_id))
        snapshot = self.snapshot()
        with interleave_before(self.store, "workspace.approval_decided", self.revoke) as heads:
            with self.assertRaises(ApprovalError) as rejected:
                inbox.record_decision(principal, review_id, **payload, decision="approved")
        self.assertEqual(rejected.exception.code, "review_changed")
        self.assertEqual(len(heads), 1)
        self.assertTrue(snapshot.expected_heads.items() <= heads[0].items())
        self.assertEqual(self.task_events(), source_before)
        self.assertEqual(self.store.verify_stream(inbox.stream_id(review_id)), inbox_before)
        self.assertEqual(self.effect(proposal).status, EffectStatus.INTENT_RECORDED)
        self.assertEqual(self.client.calls, [])

    def test_recorded_authenticated_receipt_remains_readable_after_capability_revoke(self):
        proposal = self.prepare()
        inbox, principal, review_id, payload = self.inbox(proposal)
        decided = inbox.record_decision(principal, review_id, **payload, decision="approved")
        self.revoke()
        before = self.ledger_rows()
        view = inbox.get_review(principal, review_id)
        self.assertEqual(view["status"], "approved")
        self.assertEqual(view["receipt"], decided["receipt"])
        self.assertEqual(self.ledger_rows(), before)
        self.assertEqual(self.client.calls, [])


if __name__ == "__main__":
    unittest.main()
