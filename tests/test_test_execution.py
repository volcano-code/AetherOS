"""Durable test workflow contracts; containers are verified separately in CI."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.capabilities import CapabilityRegistry
from aetheros.effects import EffectCoordinator, EffectStatus
from aetheros.effects.gateway import DispatchDenied
from aetheros.harness import HarnessSpec
from aetheros.ledger import ConcurrentAppendError, SQLiteEventStore
from aetheros.ledger.models import canonical_json
from aetheros.security.approval import ApprovalRequest, decide
from aetheros.tasks import TaskExecutionError, TaskExecutionUnknown, TaskOrchestrator, TaskState
from aetheros.tasks.test_execution import TestExecutionService
from aetheros.tasks.workspace import WorkspaceTaskService
from aetheros.tasks.workspace_review_store import WorkspaceReviewStore
from aetheros.testing.backend import DockerTestBackend, TestBackendResult, TestLimits
from aetheros.testing.evidence import TestEvidenceError, TestEvidenceStore
from aetheros.testing.snapshot import SnapshotError, SnapshotStore
from aetheros.workspaces.files import ScopedWorkspace, WorkspaceSpec

BEFORE = "def add(a, b):\n    return a - b\n"
AFTER = "def add(a, b):\n    return a + b\n"


class FileClient:
    def __init__(self, workspace):
        self.workspace = workspace
        self.session_id = "registry-worker:tests"

    def invoke(self, arguments, *, fence, heartbeat=None):
        if heartbeat:
            heartbeat()
        return ScopedWorkspace(self.workspace).apply(arguments, fence=fence)


class ControlledBackend:
    """Replace only Docker transport; retain production policy/result contracts."""

    def __init__(self):
        self.configuration = DockerTestBackend("sha256:" + "a" * 64)
        self.calls = []
        self.status = "passed"
        self.before_run = None
        self.lose_ack = False
        self.override = None

    @property
    def descriptor(self):
        return self.configuration.descriptor

    @property
    def digest(self):
        return self.configuration.digest

    def run(self, *, run_id, snapshot_root):
        self.calls.append((run_id, snapshot_root))
        if self.before_run:
            self.before_run()
        if self.lose_ack:
            raise TimeoutError("private daemon detail must not enter ledger")
        status = self.status
        reasons = {
            "passed": "command_completed", "failed": "command_failed",
            "timed_out": "deadline_exceeded", "output_limit": "output_limit_exceeded",
            "unknown": "cleanup_unconfirmed",
        }
        result = TestBackendResult(
            run_id=run_id, status=status, exit_code=0 if status == "passed" else 1,
            stdout="PRIVATE_TEST_OUTPUT", stderr="", container_id="c" * 64,
            container_name="aetheros-test-" + run_id,
            image_id=self.descriptor["image_id"], backend_digest=self.digest,
            termination_confirmed=True, cleanup_confirmed=status != "unknown",
            reason_code=reasons[status], duration_ms=20,
        )
        return self.override(result) if self.override else result


class TestExecutionWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "tests").mkdir()
        (self.source / "example.py").write_text(BEFORE)
        (self.source / "tests" / "__init__.py").write_text("")
        (self.source / "tests" / "test_example.py").write_text(
            "import unittest\nfrom example import add\n"
            "class Addition(unittest.TestCase):\n"
            "    def test_add(self): self.assertEqual(add(2, 3), 5)\n"
        )
        self.workspace = WorkspaceSpec(
            self.source, ("example.py", "tests/__init__.py", "tests/test_example.py"), "tests",
        )
        self.store = SQLiteEventStore(self.root / "ledger.sqlite")
        self.tasks = TaskOrchestrator(self.store)
        self.harness = HarnessSpec("reviewed-tests", "Review edits, then test the exact snapshot.")
        self.tasks.create_task(user_id="owner", goal="Fix addition", harness=self.harness, task_id="edit")
        self.reviews = WorkspaceReviewStore(self.root / "reviews")
        client = FileClient(self.workspace)
        capabilities = CapabilityRegistry()
        manifest = self.workspace.manifest
        request = ApprovalRequest("capability", "owner", "sha256:" + manifest.digest)
        capabilities.review(manifest, approval=decide(
            request, actor_id="owner", action_digest=request.action_digest, approve=True,
        ))
        capabilities.pin(client.session_id, manifest)
        editor = WorkspaceTaskService(self.tasks, client, capabilities, review_store=self.reviews)
        change = editor.prepare(
            "edit", harness=self.harness, path="example.py", replacement=AFTER,
            expires_at=self.expiry(),
        )
        editor.execute(change, self.approve(change))
        self.snapshots = SnapshotStore(self.root / "snapshots")
        self.evidence = TestEvidenceStore(self.root / "evidence")
        self.backend = ControlledBackend()
        self.service = TestExecutionService(
            self.tasks, self.snapshots, self.evidence, self.backend,
            workspace=self.workspace, review_store=self.reviews,
        )

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    @staticmethod
    def expiry():
        return datetime.now(timezone.utc) + timedelta(minutes=5)

    @staticmethod
    def approve(proposal, approved=True):
        request = proposal.approval_request
        return decide(
            request, actor_id=request.user_id, action_digest=request.action_digest,
            approve=approved,
        )

    def prepare(self, **kwargs):
        return self.service.prepare(
            kwargs.pop("task_id", "edit"), harness=kwargs.pop("harness", self.harness),
            expires_at=kwargs.pop("expires_at", self.expiry()), **kwargs,
        )

    def effect(self, proposal):
        return EffectCoordinator(self.store).get(proposal.action.stream_id, proposal.run_id)

    def test_prepare_pins_source_snapshot_harness_and_backend_without_execution(self):
        proposal = self.prepare()
        self.assertEqual(self.backend.calls, [])
        self.assertEqual(self.effect(proposal).status, EffectStatus.INTENT_RECORDED)
        self.assertEqual(proposal.action.arguments["revision"], proposal.snapshot.revision)
        self.assertEqual(proposal.action.scope.harness_digest, self.harness.digest)
        self.assertEqual(proposal.backend_digest, self.backend.digest)
        self.assertEqual((proposal.snapshot.root / "example.py").read_text(), AFTER)
        events = self.store.verify_stream(self.service.stream_id(proposal.run_id))
        self.assertNotIn(AFTER, canonical_json([event.payload for event in events]))
        self.assertEqual(self.tasks.get_task("edit").state, TaskState.COMPLETED)

    def test_approval_is_required_and_binds_exact_owner_and_action(self):
        proposal = self.prepare()
        approved = self.approve(proposal)
        for receipt in (
            proposal.approval_request, replace(approved, user_id="other"),
            replace(approved, decided_by="other"), replace(approved, request_id="other"),
            replace(approved, action_digest="sha256:" + "f" * 64),
        ):
            with self.subTest(receipt=receipt):
                with self.assertRaises(DispatchDenied):
                    self.service.execute(proposal, receipt)
                self.assertEqual(self.effect(proposal).status, EffectStatus.INTENT_RECORDED)
        self.assertEqual(self.backend.calls, [])

    def test_execute_consumes_once_then_persists_private_bound_evidence(self):
        proposal = self.prepare()

        def check_dispatch():
            self.assertEqual(self.effect(proposal).status, EffectStatus.DISPATCH_STARTED)

        self.backend.before_run = check_dispatch
        original_task = self.store.verify_stream("task:edit")
        result = self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(result.status, "passed")
        self.assertEqual(result.report["revision"], proposal.snapshot.revision)
        self.assertEqual(result.report["action_digest"], proposal.action.action_digest)
        self.assertEqual(result.report["result"]["stdout"], "PRIVATE_TEST_OUTPUT")
        self.assertEqual(len(self.backend.calls), 1)
        self.assertEqual(self.store.verify_stream("task:edit"), original_task)
        run_events = self.store.verify_stream(self.service.stream_id(proposal.run_id))
        effect_events = self.store.verify_stream(proposal.action.stream_id)
        encoded = canonical_json([event.payload for event in (*run_events, *effect_events)])
        self.assertNotIn("PRIVATE_TEST_OUTPUT", encoded)
        self.assertEqual(self.service.read_result(proposal.run_id), result)

    def test_denial_never_invokes_or_issues_authority_and_cannot_be_replaced(self):
        proposal = self.prepare()
        result = self.service.execute(proposal, self.approve(proposal, approved=False))
        self.assertEqual(result.status, "denied")
        self.assertEqual(self.service.read_result(proposal.run_id).status, "denied")
        self.assertEqual(self.effect(proposal).status, EffectStatus.INTENT_RECORDED)
        with self.assertRaises(TaskExecutionError):
            self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.backend.calls, [])

    def test_decision_is_immutable_and_idempotent_before_claim(self):
        proposal = self.prepare()
        receipt = self.approve(proposal)
        self.service.record_decision(proposal, receipt)
        before = self.store.verify_stream(self.service.stream_id(proposal.run_id))
        self.service.record_decision(proposal, receipt)
        self.assertEqual(self.store.verify_stream(self.service.stream_id(proposal.run_id)), before)
        self.assertEqual(self.service.decision(proposal.run_id), receipt)
        with self.assertRaises(DispatchDenied):
            self.service.record_decision(proposal, self.approve(proposal, approved=False))
        self.assertEqual(self.backend.calls, [])

    def test_fresh_host_restores_exact_pending_proposal_and_durable_decision(self):
        proposal = self.prepare()
        receipt = self.approve(proposal)
        self.service.record_decision(proposal, receipt)
        self.store.close()
        self.store = SQLiteEventStore(self.root / "ledger.sqlite")
        self.tasks = TaskOrchestrator(self.store)
        replacement = TestExecutionService(
            self.tasks, SnapshotStore(self.root / "snapshots"),
            TestEvidenceStore(self.root / "evidence"), self.backend,
            workspace=WorkspaceSpec.from_dict(self.workspace.to_dict()),
            review_store=WorkspaceReviewStore(self.root / "reviews"),
        )
        restored = replacement.restore(proposal.run_id)
        self.assertEqual(restored.action.action_digest, proposal.action.action_digest)
        self.assertEqual(restored.snapshot.digest, proposal.snapshot.digest)
        self.assertEqual(replacement.decision(proposal.run_id), receipt)
        self.assertEqual(replacement.execute(restored, receipt).status, "passed")

    def test_completed_attempt_cannot_be_executed_or_restored_again(self):
        proposal = self.prepare()
        receipt = self.approve(proposal)
        self.service.execute(proposal, receipt)
        for operation in (
            lambda: self.service.execute(proposal, receipt),
            lambda: self.service.restore(proposal.run_id),
        ):
            with self.assertRaises(TaskExecutionError):
                operation()
        self.assertEqual(len(self.backend.calls), 1)

    def test_lost_acknowledgement_is_unknown_and_non_replayable(self):
        proposal = self.prepare()
        self.backend.lose_ack = True
        with self.assertRaises(TaskExecutionUnknown):
            self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.effect(proposal).status, EffectStatus.UNKNOWN)
        self.assertEqual(self.service.read_result(proposal.run_id).status, "unknown")
        with self.assertRaises(TaskExecutionError):
            self.service.restore(proposal.run_id)
        self.assertEqual(len(self.backend.calls), 1)
        encoded = canonical_json([
            event.payload for event in self.store.verify_stream(self.service.stream_id(proposal.run_id))
        ])
        self.assertNotIn("private daemon detail", encoded)

    def test_cleanup_uncertainty_retains_evidence_without_certifying_success(self):
        proposal = self.prepare()
        self.backend.status = "unknown"
        with self.assertRaises(TaskExecutionUnknown):
            self.service.execute(proposal, self.approve(proposal))
        result = self.service.read_result(proposal.run_id)
        self.assertEqual(result.status, "unknown")
        self.assertFalse(result.report["result"]["cleanup_confirmed"])
        self.assertEqual(self.effect(proposal).status, EffectStatus.UNKNOWN)

    def test_confirmed_failure_timeout_and_output_limit_settle_failed(self):
        for status in ("failed", "timed_out", "output_limit"):
            with self.subTest(status=status):
                proposal = self.prepare()
                self.backend.status = status
                result = self.service.execute(proposal, self.approve(proposal))
                self.assertEqual(result.status, status)
                self.assertEqual(self.effect(proposal).status, EffectStatus.FAILED)
                self.assertEqual(self.tasks.get_task("edit").state, TaskState.COMPLETED)

    def test_later_source_changes_do_not_relabel_or_change_the_approved_snapshot(self):
        proposal = self.prepare()
        (self.source / "example.py").write_text(BEFORE)

        def check_snapshot():
            self.assertEqual((self.backend.calls[-1][1] / "example.py").read_text(), AFTER)

        self.backend.before_run = check_snapshot
        result = self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(result.status, "passed")
        self.assertEqual(result.report["revision"], proposal.snapshot.revision)
        self.assertEqual((self.source / "example.py").read_text(), BEFORE)
        self.assertNotEqual(self.snapshots.revision_for(self.workspace), result.report["revision"])

    def test_changed_source_before_preparation_is_rejected(self):
        (self.source / "example.py").write_text(BEFORE)
        with self.assertRaises(TaskExecutionError):
            self.prepare()
        self.assertEqual(self.backend.calls, [])

    def test_only_completed_workspace_edits_and_exact_harness_are_accepted(self):
        self.tasks.create_task(
            user_id="owner", goal="Not executed", harness=self.harness, task_id="unfinished",
        )
        with self.assertRaises(TaskExecutionError):
            self.prepare(task_id="unfinished")
        with self.assertRaises(TaskExecutionError):
            self.prepare(harness=HarnessSpec("other", "Other instructions"))
        self.assertEqual(self.backend.calls, [])

    def test_backend_policy_change_invalidates_pending_approval(self):
        proposal = self.prepare()
        self.backend.configuration = DockerTestBackend(
            self.backend.descriptor["image_id"], limits=TestLimits(timeout_seconds=60),
        )
        with self.assertRaises(DispatchDenied):
            self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.backend.calls, [])
        self.assertEqual(self.effect(proposal).status, EffectStatus.INTENT_RECORDED)

    def test_backend_policy_change_after_claim_cannot_launch(self):
        proposal = self.prepare()
        original = self.store.append_batch

        def change_after_claim(events, **kwargs):
            recorded = original(events, **kwargs)
            if any(event.event_type == "test.claimed" for event in events):
                self.backend.configuration = DockerTestBackend(
                    self.backend.descriptor["image_id"], limits=TestLimits(timeout_seconds=60),
                )
            return recorded

        with patch.object(self.store, "append_batch", side_effect=change_after_claim):
            with self.assertRaises(TaskExecutionUnknown):
                self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.backend.calls, [])
        self.assertEqual(self.effect(proposal).status, EffectStatus.INTENT_RECORDED)
        self.assertEqual(self.service.read_result(proposal.run_id).status, "unknown")

    def test_backend_policy_change_during_final_snapshot_check_cannot_launch(self):
        proposal = self.prepare()
        original = self.snapshots.validate
        checks = 0

        def change_after_validation(snapshot):
            nonlocal checks
            result = original(snapshot)
            checks += 1
            if checks == 2:
                self.backend.configuration = DockerTestBackend("sha256:" + "b" * 64)
            return result

        with patch.object(self.snapshots, "validate", side_effect=change_after_validation):
            with self.assertRaises(TaskExecutionUnknown):
                self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.backend.calls, [])
        self.assertEqual(self.effect(proposal).status, EffectStatus.DISPATCH_STARTED)
        self.assertEqual(self.service.read_result(proposal.run_id).status, "unknown")

    def test_changed_snapshot_is_rejected_before_permit(self):
        proposal = self.prepare()
        path = proposal.snapshot.root / "example.py"
        path.chmod(0o644)
        path.write_text("tampered")
        path.chmod(0o444)
        with self.assertRaises(SnapshotError):
            self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.backend.calls, [])
        self.assertEqual(self.effect(proposal).status, EffectStatus.INTENT_RECORDED)

    def test_changed_snapshot_during_execution_cannot_publish_passed_evidence(self):
        proposal = self.prepare()

        def tamper():
            path = proposal.snapshot.root / "example.py"
            path.chmod(0o644)
            path.write_text("tampered")
            path.chmod(0o444)

        self.backend.before_run = tamper
        with self.assertRaises(TaskExecutionUnknown):
            self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.effect(proposal).status, EffectStatus.UNKNOWN)
        self.assertEqual(self.service.read_result(proposal.run_id).status, "unknown")

    def test_result_for_another_run_is_rejected(self):
        proposal = self.prepare()

        def misbind(result):
            other = str(uuid4())
            return replace(result, run_id=other, container_name="aetheros-test-" + other)

        self.backend.override = misbind
        with self.assertRaises(TaskExecutionUnknown):
            self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.effect(proposal).status, EffectStatus.UNKNOWN)

    def test_evidence_persistence_failure_does_not_claim_a_completed_test(self):
        proposal = self.prepare()
        with patch.object(self.evidence, "save", side_effect=OSError("disk unavailable")):
            with self.assertRaises(TaskExecutionUnknown):
                self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.effect(proposal).status, EffectStatus.UNKNOWN)
        self.assertEqual(self.service.read_result(proposal.run_id).status, "unknown")
        self.assertEqual(len(self.backend.calls), 1)

    def test_terminal_write_failure_keeps_known_effect_and_unknown_workflow_separate(self):
        proposal = self.prepare()
        original = self.store.append_batch

        def fail_terminal(events, **kwargs):
            if any(event.event_type == "test.completed" for event in events):
                raise OSError("terminal commit unavailable")
            return original(events, **kwargs)

        with patch.object(self.store, "append_batch", side_effect=fail_terminal):
            with self.assertRaises(TaskExecutionUnknown):
                self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.effect(proposal).status, EffectStatus.SUCCEEDED)
        result = self.service.read_result(proposal.run_id)
        self.assertEqual(result.status, "unknown")
        self.assertEqual(result.report["result"]["status"], "passed")
        with self.assertRaises(TaskExecutionError):
            self.service.restore(proposal.run_id)

    def test_competing_hosts_claim_exactly_one_attempt(self):
        proposal = self.prepare()
        second_store = SQLiteEventStore(self.root / "ledger.sqlite")
        second = TestExecutionService(
            TaskOrchestrator(second_store), SnapshotStore(self.root / "snapshots"),
            TestEvidenceStore(self.root / "evidence"), self.backend,
            workspace=self.workspace, review_store=WorkspaceReviewStore(self.root / "reviews"),
        )
        barrier = threading.Barrier(2)

        def synchronized(original):
            def append(events, **kwargs):
                if any(event.event_type == "test.claimed" for event in events):
                    barrier.wait(timeout=5)
                return original(events, **kwargs)
            return append

        try:
            with (
                patch.object(self.store, "append_batch", side_effect=synchronized(self.store.append_batch)),
                patch.object(second_store, "append_batch", side_effect=synchronized(second_store.append_batch)),
                ThreadPoolExecutor(max_workers=2) as pool,
            ):
                futures = [
                    pool.submit(service.execute, proposal, self.approve(proposal))
                    for service in (self.service, second)
                ]
                results, errors = [], []
                for future in futures:
                    try:
                        results.append(future.result(timeout=10))
                    except ConcurrentAppendError as error:
                        errors.append(error)
            self.assertEqual(len(results), 1)
            self.assertEqual(len(errors), 1)
            self.assertEqual(results[0].status, "passed")
            self.assertEqual(len(self.backend.calls), 1)
        finally:
            second_store.close()

    def test_expired_action_cannot_start_a_container(self):
        proposal = self.prepare()
        self.service._clock = lambda: proposal.action.expires_at + timedelta(seconds=1)
        with self.assertRaises(DispatchDenied):
            self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.backend.calls, [])

    def test_historical_result_read_does_not_require_current_backend_or_run_again(self):
        proposal = self.prepare()
        result = self.service.execute(proposal, self.approve(proposal))
        self.backend.configuration = DockerTestBackend("sha256:" + "b" * 64)
        self.assertEqual(self.service.read_result(proposal.run_id), result)
        self.assertEqual(len(self.backend.calls), 1)

    def test_tampered_private_report_is_rejected_on_readback(self):
        proposal = self.prepare()
        self.service.execute(proposal, self.approve(proposal))
        path = self.evidence.root / (proposal.run_id + ".json")
        raw = path.read_bytes()
        path.write_bytes(raw.replace(b"PRIVATE_TEST_OUTPUT", b"FORGED_TEST_OUTPUT_"))
        with self.assertRaises(TestEvidenceError):
            self.service.read_result(proposal.run_id)

    def test_private_stores_must_not_be_inside_the_editable_workspace(self):
        with self.assertRaises(ValueError):
            TestExecutionService(
                self.tasks, self.snapshots, TestEvidenceStore(self.source / "reports"),
                self.backend, workspace=self.workspace, review_store=self.reviews,
            )


if __name__ == "__main__":
    unittest.main()
