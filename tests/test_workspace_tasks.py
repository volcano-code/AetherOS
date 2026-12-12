"""Task/approval/effect integration with real files and a controllable transport.

The client below replaces only the subprocess boundary. The separate cloud
probe exercises the actual pinned Hermes registry worker in another process.
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from aetheros.capabilities import CapabilityRegistry
from aetheros.delivery.artifacts import DeliveryArtifactStore
from aetheros.effects import EffectCoordinator, EffectStatus
from aetheros.effects.gateway import DispatchDenied, DispatchGateway, content_digest
from aetheros.harness import HarnessSpec
from aetheros.integrations.github import GitHubIssueClient, GitHubIssueSnapshot
from aetheros.ledger import ConcurrentAppendError, EventAppend, GENESIS_HASH, SQLiteEventStore
from aetheros.ledger.models import canonical_json
from aetheros.security.approval import ApprovalRequest, decide
from aetheros.tasks import TaskExecutionError, TaskExecutionUnknown, TaskOrchestrator, TaskState
from aetheros.tasks.github_issue import GitHubIssueService
from aetheros.tasks.model_proposal import ProposalContext
from aetheros.tasks.workspace_execution_recovery import WorkspaceExecutionRecovery
from aetheros.tasks.workspace_recovery import WorkspaceReviewRecovery
from aetheros.tasks.workspace_review_store import WorkspaceReviewStore
from aetheros.tasks.workspace import WorkspaceTaskService
from aetheros.workspaces.files import ScopedWorkspace, WorkspaceSpec
from scripts.ci.github_fixture import GitHubFixture


BEFORE = "def add(a, b):\n    return a - b\n"
AFTER = "def add(a, b):\n    return a + b\n"


class ControlledClient:
    """A trusted host test client, never a model-supplied executor."""

    def __init__(self, workspace):
        self.workspace = workspace
        self.session_id = "registry-worker:test-session"
        self.calls = []
        self.before_invoke = None
        self.lose_result = False
        self.override_result = None

    def invoke(self, arguments, *, fence, heartbeat=None):
        self.calls.append(arguments)
        if self.before_invoke:
            self.before_invoke()
        result = ScopedWorkspace(self.workspace).apply(arguments, fence=fence)
        if self.lose_result:
            raise TimeoutError("private transport detail after the write")
        return self.override_result if self.override_result is not None else result


class WorkspaceTaskTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "workspace"
        self.root.mkdir()
        self.path = self.root / "example.py"
        self.path.write_text(BEFORE, encoding="utf-8")
        self.workspace = WorkspaceSpec(self.root, ("example.py",), "test-workspace")
        self.client = ControlledClient(self.workspace)
        self.capabilities = CapabilityRegistry()
        self.review_capability(True)
        self.capabilities.pin(self.client.session_id, self.workspace.manifest)
        self.store = SQLiteEventStore(Path(self.temp.name) / "ledger.sqlite")
        self.tasks = TaskOrchestrator(self.store)
        self.harness = HarnessSpec("workspace-review", "Prepare only the approved text change.")
        self.tasks.create_task(
            user_id="owner", goal="Correct the addition example", harness=self.harness,
            task_id="workspace-task",
        )
        self.artifacts = WorkspaceReviewStore(Path(self.temp.name) / "reviews")
        self.service = WorkspaceTaskService(
            self.tasks, self.client, self.capabilities, review_store=self.artifacts,
        )

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def review_capability(self, approved):
        manifest = self.workspace.manifest
        digest = "sha256:" + manifest.digest
        receipt = decide(
            ApprovalRequest("capability-review", "owner", digest),
            actor_id="owner", action_digest=digest, approve=approved,
        )
        self.capabilities.review(manifest, approval=receipt)

    def prepare(self, **kwargs):
        return self.service.prepare(
            "workspace-task", harness=kwargs.pop("harness", self.harness),
            path=kwargs.pop("path", "example.py"), replacement=kwargs.pop("replacement", AFTER),
            expires_at=kwargs.pop("expires_at", datetime.now(timezone.utc) + timedelta(minutes=5)),
            **kwargs,
        )

    @staticmethod
    def approval(proposal, approved=True):
        request = proposal.approval_request
        return decide(
            request, actor_id=request.user_id, action_digest=request.action_digest,
            approve=approved,
        )

    def effect(self, proposal):
        return EffectCoordinator(self.store).get(proposal.action.stream_id, proposal.action.effect_id)

    @staticmethod
    def candidate(task_id="workspace-task", issue=None):
        issue = issue or GitHubIssueSnapshot(
            "example/repo", 1, 2, 3, "https://github.com/example/repo/issues/3",
            "Private title", "PRIVATE_ISSUE_BODY", "open", 4, "author",
            "2026-12-10T00:00:00Z", "2026-12-10T00:00:00Z", False,
        )
        context = ProposalContext(issue, "a" * 40, "example.py", BEFORE, task_id)
        return context, context.parse(canonical_json({
            "version": 1, "path": context.path, "context_digest": context.digest,
            "replacement": AFTER, "explanation": "PRIVATE_EXPLANATION",
        }))

    def model_events(self, context, edit, *, reserve=None, settle=None):
        stream = "model-proposal:" + content_digest(context.task_id)
        result = self.store.append_batch([
            EventAppend(stream, "model.proposal_reserved", "host", {
                "context_digest": context.digest, "harness_digest": self.harness.digest,
                **(reserve or {}),
            }),
            EventAppend(stream, "model.proposal_settled", "host", {
                "context_digest": context.digest, "candidate_digest": content_digest(edit.to_dict()),
                "status": "accepted", **(settle or {}),
            }),
        ], expected_heads={stream: GENESIS_HASH})
        return result[-1]

    def prepare_candidate(self, context, edit):
        return self.service.prepare_candidate(
            context, edit, harness=self.harness, expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        )

    def test_candidate_review_keeps_provenance_private_and_denial_never_dispatches(self):
        context, edit = self.candidate()
        self.model_events(context, edit)
        proposal = self.prepare_candidate(context, edit)
        self.assertEqual(proposal.preview.edit, edit)
        self.assertEqual(self.tasks.get_task(context.task_id).state, TaskState.WAITING_APPROVAL)
        events = self.store.verify_stream("task:workspace-task")
        bound, = [e.payload for e in events if e.event_type == "workspace.model_candidate_bound"]
        self.assertEqual(dict(bound), {
            "version": 1, "task_id": context.task_id, "execution_id": proposal.action.scope.execution_id,
            "effect_id": proposal.action.effect_id, "action_digest": proposal.action.action_digest,
            "context_digest": context.digest, "candidate_digest": content_digest(edit.to_dict()),
        })
        serialized = canonical_json([e.payload for e in events])
        for private in ("PRIVATE_ISSUE_BODY", "PRIVATE_EXPLANATION", "return a + b", "return a - b"):
            self.assertNotIn(private, serialized)
        restored = WorkspaceReviewRecovery(self.service).restore(context.task_id)
        self.assertEqual(restored.proposal, proposal)
        self.assertFalse(restored.decision_recorded)
        result = self.service.execute(proposal, self.approval(proposal, approved=False))
        self.assertEqual(result.status, "denied")
        self.assertEqual(self.effect(proposal).status, EffectStatus.INTENT_RECORDED)
        self.assertEqual(self.path.read_text(), BEFORE)
        self.assertEqual(self.client.calls, [])

    def test_candidate_requires_the_matching_reservation_and_accepted_result(self):
        for index, fields in enumerate((
            None, {"reserve": {"harness_digest": "0" * 64}},
            {"reserve": {"context_digest": "0" * 64}}, {"settle": {"status": "unknown"}},
            {"settle": {"context_digest": "0" * 64}}, {"settle": {"candidate_digest": "0" * 64}},
        )):
            task_id = f"misbound-{index}"
            self.tasks.create_task(user_id="owner", goal="Fix", harness=self.harness, task_id=task_id)
            context, edit = self.candidate(task_id)
            if fields is not None:
                self.model_events(context, edit, **fields)
            with self.subTest(fields=fields), self.assertRaises(TaskExecutionError):
                self.prepare_candidate(context, edit)
            self.assertEqual(self.tasks.get_task(task_id).state, TaskState.CREATED)
        self.assertEqual(self.client.calls, [])

    def test_candidate_cannot_be_substituted_or_rebased_on_changed_bytes(self):
        context, edit = self.candidate()
        self.model_events(context, edit)
        for changed in (
            replace(edit, path="other.py"), replace(edit, expected_sha256="b" * 64),
            replace(edit, replacement=BEFORE), replace(edit, replacement="different\n"),
        ):
            with self.assertRaises(TaskExecutionError):
                self.prepare_candidate(context, changed)
        self.path.write_text("intervening change\n")
        with patch.object(self.artifacts, "save") as save, self.assertRaises(TaskExecutionError):
            self.prepare_candidate(context, edit)
        save.assert_not_called()
        self.assertEqual(self.tasks.get_task(context.task_id).state, TaskState.CREATED)
        self.assertEqual(self.path.read_text(), "intervening change\n")
        self.assertEqual(self.client.calls, [])

    def test_candidate_source_is_checked_inside_the_atomic_prepare_batch(self):
        context, edit = self.candidate()
        settled = self.model_events(context, edit)
        append = self.store.append_batch

        def interleave(events, *, expected_heads):
            self.assertEqual(expected_heads[settled.stream_id], settled.event_hash)
            self.assertEqual(expected_heads["github-issue:workspace-task"], GENESIS_HASH)
            append([EventAppend(settled.stream_id, "fixture.changed", "other", {})],
                   expected_heads={settled.stream_id: settled.event_hash})
            return append(events, expected_heads=expected_heads)

        with patch.object(self.store, "append_batch", side_effect=interleave), \
                self.assertRaises(ConcurrentAppendError):
            self.prepare_candidate(context, edit)
        self.assertEqual(len(self.store.verify_stream("task:workspace-task")), 1)
        self.assertEqual(self.client.calls, [])

    def test_issue_bound_candidate_cannot_silently_use_a_different_snapshot(self):
        root = Path(self.temp.name)
        fixture = GitHubFixture(root / "remote", {"example.py": BEFORE})
        issues = GitHubIssueService(
            self.tasks, DeliveryArtifactStore(root / "issues"),
            GitHubIssueClient("fixture/agent-project", 4242, fixture),
        )
        for changed in (True, False):
            binding = issues.create_task(
                13, user_id="owner", goal="Fix addition", harness=self.harness,
            )
            issue = replace(binding.issue, body="new request") if changed else binding.issue
            context, edit = self.candidate(binding.task_id, issue)
            self.model_events(context, edit)
            if changed:
                with self.assertRaises(TaskExecutionError):
                    self.prepare_candidate(context, edit)
            else:
                proposal = self.prepare_candidate(context, edit)
                self.assertEqual(proposal.task_id, binding.task_id)
                self.assertEqual(proposal.action.scope.approver_id, binding.user_id)
        self.assertEqual(self.client.calls, [])
        self.assertEqual(fixture.mutation_count, 0)

    def test_approved_candidate_retains_unknown_and_recovery_never_replays(self):
        context, edit = self.candidate()
        self.model_events(context, edit)
        proposal = self.prepare_candidate(context, edit)
        approval = self.approval(proposal)
        self.service.record_decision(proposal, approval)
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.path.read_text(), BEFORE)
        self.client.lose_result = True
        with self.assertRaises(TaskExecutionUnknown):
            self.service.execute(proposal, approval)
        report = WorkspaceExecutionRecovery(
            self.tasks, self.artifacts, workspace=self.workspace,
        ).recover(context.task_id)
        self.assertEqual(report.effect_status, EffectStatus.UNKNOWN)
        self.assertEqual(report.observation, "after")
        self.assertEqual(len(self.client.calls), 1)
        self.assertEqual(self.path.read_text(), AFTER)

    def test_preparation_presents_diff_and_waits_without_writing_or_starting_worker(self):
        proposal = self.prepare()
        self.assertEqual(self.tasks.get_task("workspace-task").state, TaskState.WAITING_APPROVAL)
        self.assertEqual(self.path.read_text(), BEFORE)
        self.assertEqual(self.client.calls, [])
        self.assertIn("-    return a - b", proposal.preview.unified_diff)
        self.assertIn("+    return a + b", proposal.preview.unified_diff)
        self.assertEqual(proposal.action.scope.hermes_session_id, self.client.session_id)
        self.assertEqual(proposal.action.scope.harness_digest, self.harness.digest)
        self.assertEqual(proposal.action.arguments["workspace_digest"], self.workspace.digest)
        self.assertEqual(self.effect(proposal).status, EffectStatus.INTENT_RECORDED)
        task_events = self.store.verify_stream("task:workspace-task")
        self.assertTrue(any(e.event_type == "workspace.change_prepared" for e in task_events))
        self.assertFalse(any(e.event_type == "workspace.model_candidate_bound" for e in task_events))
        self.assertFalse(any(e.event_type == "execution.session_started" for e in task_events))

    def test_approved_task_consumes_permit_before_real_write_and_completes(self):
        proposal = self.prepare()

        def check_durable_consume():
            self.assertEqual(self.effect(proposal).status, EffectStatus.DISPATCH_STARTED)
            self.assertEqual(self.tasks.get_task("workspace-task").state, TaskState.RUNNING)

        self.client.before_invoke = check_durable_consume
        result = self.service.execute(proposal, self.approval(proposal))
        self.assertEqual(result.status, "applied")
        self.assertEqual(result.task.state, TaskState.COMPLETED)
        self.assertEqual(result.effect_id, proposal.action.effect_id)
        self.assertEqual(self.path.read_text(), AFTER)
        self.assertEqual(len(self.client.calls), 1)
        self.assertEqual(self.effect(proposal).status, EffectStatus.SUCCEEDED)

    def test_wrong_or_pending_receipt_leaves_waiting_task_and_file_unchanged(self):
        proposal = self.prepare()
        approved = self.approval(proposal)
        receipts = (
            proposal.approval_request,
            replace(approved, user_id="another-owner"),
            replace(approved, decided_by="another-owner"),
            replace(approved, action_digest="sha256:" + "0" * 64),
        )
        for receipt in receipts:
            with self.subTest(receipt=receipt):
                with self.assertRaises((DispatchDenied, TaskExecutionError, ValueError)):
                    self.service.execute(proposal, receipt)
                self.assertEqual(self.tasks.get_task("workspace-task").state,
                                 TaskState.WAITING_APPROVAL)
                self.assertEqual(self.effect(proposal).status, EffectStatus.INTENT_RECORDED)
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.path.read_text(), BEFORE)

    def test_declined_exact_change_cancels_without_issuing_a_permit(self):
        proposal = self.prepare()
        result = self.service.execute(proposal, self.approval(proposal, approved=False))
        self.assertEqual(result.status, "denied")
        self.assertEqual(result.task.state, TaskState.CANCELLED)
        self.assertEqual(self.effect(proposal).status, EffectStatus.INTENT_RECORDED)
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.path.read_text(), BEFORE)

    def test_expired_approval_is_rejected_without_resuming_the_task(self):
        proposal = self.prepare()
        gateway = DispatchGateway(
            self.store, proposal.action.scope,
            clock=lambda: proposal.action.expires_at + timedelta(seconds=1),
        )
        with patch.object(self.service, "_gateway", return_value=gateway):
            with self.assertRaises((DispatchDenied, TaskExecutionError, ValueError)):
                self.service.execute(proposal, self.approval(proposal))
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.tasks.get_task("workspace-task").state, TaskState.WAITING_APPROVAL)

    def test_wrong_harness_and_unadmitted_path_do_not_start_an_execution(self):
        wrong = HarnessSpec("different-harness", "Different instructions.")
        with self.assertRaises((TaskExecutionError, ValueError)):
            self.prepare(harness=wrong)
        with self.assertRaises((TaskExecutionError, ValueError, PermissionError)):
            self.prepare(path="unadmitted.py")
        self.assertEqual(self.tasks.get_task("workspace-task").state, TaskState.CREATED)
        events = self.store.verify_stream("task:workspace-task")
        self.assertFalse(any(e.event_type.startswith("execution.") for e in events))
        self.assertEqual(self.client.calls, [])

    def test_repreparing_a_waiting_task_cannot_replace_the_pending_action(self):
        proposal = self.prepare()
        events = self.store.verify_stream("task:workspace-task")
        with self.assertRaises((TaskExecutionError, ValueError)):
            self.prepare(replacement="unapproved replacement\n")
        self.assertEqual(self.store.verify_stream("task:workspace-task"), events)
        self.assertEqual(self.effect(proposal).status, EffectStatus.INTENT_RECORDED)

    def test_atomic_preparations_commit_only_one_complete_review(self):
        second_store = SQLiteEventStore(Path(self.temp.name) / "ledger.sqlite")
        second_tasks = TaskOrchestrator(second_store)
        second_service = WorkspaceTaskService(
            second_tasks, self.client, self.capabilities, review_store=self.artifacts,
        )
        barrier = threading.Barrier(2)
        preview_lock = threading.Lock()
        original_preview = ScopedWorkspace.preview

        def serialized_preview(workspace, path, replacement):
            # Exercise the database claim race after both real previews. The
            # workspace's separate nonblocking file lock correctly rejects a
            # simultaneous preview; that is not the boundary under test here.
            with preview_lock:
                return original_preview(workspace, path, replacement)

        def synchronized(original):
            def append_batch(events, **kwargs):
                barrier.wait(timeout=5)
                return original(events, **kwargs)
            return append_batch

        def prepare(service):
            try:
                return service.prepare(
                    "workspace-task", harness=self.harness, path="example.py", replacement=AFTER,
                    expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
                )
            except ConcurrentAppendError:
                return None

        try:
            with patch.object(ScopedWorkspace, "preview", autospec=True, side_effect=serialized_preview), \
                    patch.object(self.store, "append_batch", side_effect=synchronized(self.store.append_batch)), \
                    patch.object(second_store, "append_batch", side_effect=synchronized(second_store.append_batch)), \
                    ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(prepare, (self.service, second_service)))
            winners = [proposal for proposal in results if proposal is not None]
            self.assertEqual(len(winners), 1)
            events = self.store.verify_stream("task:workspace-task")
            for event_type in (
                "execution.started", "workspace.change_prepared", "workspace.review_artifact_saved",
            ):
                self.assertEqual(sum(event.event_type == event_type for event in events), 1)
            self.assertEqual(self.tasks.get_task("workspace-task").state, TaskState.WAITING_APPROVAL)
            self.assertEqual(self.effect(winners[0]).status, EffectStatus.INTENT_RECORDED)
            self.assertEqual(self.path.read_text(), BEFORE)
            self.assertEqual(self.client.calls, [])
        finally:
            second_store.close()

    def test_post_approval_external_edit_is_preserved_as_definite_conflict(self):
        proposal = self.prepare()
        outside_edit = "# Human revision after review\n"
        self.path.write_text(outside_edit)
        result = self.service.execute(proposal, self.approval(proposal))
        self.assertEqual(result.status, "rejected")
        self.assertEqual(result.task.state, TaskState.FAILED)
        self.assertEqual(self.path.read_text(), outside_edit)
        self.assertEqual(self.effect(proposal).status, EffectStatus.FAILED)
        self.assertEqual(len(self.client.calls), 1)

    def test_lost_ack_after_write_is_unknown_and_cannot_replay(self):
        proposal = self.prepare()
        self.client.lose_result = True
        with self.assertRaises(TaskExecutionUnknown):
            self.service.execute(proposal, self.approval(proposal))
        self.assertEqual(self.path.read_text(), AFTER)
        self.assertEqual(self.effect(proposal).status, EffectStatus.UNKNOWN)
        self.assertEqual(self.tasks.get_task("workspace-task").state, TaskState.FAILED)
        with self.assertRaises((TaskExecutionError, DispatchDenied, ValueError)):
            self.service.execute(proposal, self.approval(proposal))
        self.assertEqual(len(self.client.calls), 1)

    def test_completed_change_cannot_be_executed_again(self):
        proposal = self.prepare()
        approved = self.approval(proposal)
        self.service.execute(proposal, approved)
        self.path.write_text("# A later authorized edit\n")
        with self.assertRaises((TaskExecutionError, DispatchDenied, ValueError)):
            self.service.execute(proposal, approved)
        self.assertEqual(self.path.read_text(), "# A later authorized edit\n")
        self.assertEqual(len(self.client.calls), 1)

    def test_revoked_capability_prevents_dispatch_of_a_waiting_change(self):
        proposal = self.prepare()
        self.review_capability(False)
        with self.assertRaises((TaskExecutionError, DispatchDenied, RuntimeError)):
            self.service.execute(proposal, self.approval(proposal))
        self.assertEqual(self.path.read_text(), BEFORE)
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.tasks.get_task("workspace-task").state, TaskState.WAITING_APPROVAL)

    def test_worker_identity_drift_cannot_reuse_the_pending_proposal(self):
        proposal = self.prepare()
        self.client.session_id = "registry-worker:another-session"
        with self.assertRaises((TaskExecutionError, DispatchDenied, RuntimeError, ValueError)):
            self.service.execute(proposal, self.approval(proposal))
        self.assertEqual(self.path.read_text(), BEFORE)
        self.assertEqual(self.client.calls, [])

    def test_changed_action_even_with_new_receipt_does_not_match_durable_proposal(self):
        proposal = self.prepare()
        edited = proposal.action.copy_arguments()
        edited["edit"]["replacement"] = "# changed after preparation\n"
        forged = replace(proposal, action=replace(proposal.action, arguments=edited))
        with self.assertRaises((TaskExecutionError, DispatchDenied, RuntimeError, ValueError)):
            self.service.execute(forged, self.approval(forged))
        self.assertEqual(self.path.read_text(), BEFORE)
        self.assertEqual(self.client.calls, [])

    def test_forged_review_display_or_digest_is_rejected(self):
        proposal = self.prepare()
        variants = {
            "unified_diff": "No changes need review.\n",
            "before_digest": "0" * 64,
            "after_digest": "1" * 64,
            "workspace_digest": "2" * 64,
        }
        for field, value in variants.items():
            with self.subTest(field=field):
                forged = replace(proposal, preview=replace(proposal.preview, **{field: value}))
                with self.assertRaises((TaskExecutionError, DispatchDenied, ValueError)):
                    self.service.execute(forged, self.approval(forged))
        self.assertEqual(self.path.read_text(), BEFORE)
        self.assertEqual(self.client.calls, [])

    def test_pending_proposal_cannot_be_transferred_to_another_waiting_task(self):
        first = self.prepare()
        self.tasks.create_task(
            user_id="owner", goal="A separately reviewed operation", harness=self.harness,
            task_id="other-task",
        )
        second = self.service.prepare(
            "other-task", harness=self.harness, path="example.py", replacement=AFTER,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        forged = replace(first, action=replace(first.action, scope=replace(
            first.action.scope, task_id="other-task",
            execution_id=second.action.scope.execution_id,
        )))
        with self.assertRaises((TaskExecutionError, DispatchDenied, ValueError)):
            self.service.execute(forged, self.approval(forged))
        self.assertEqual(self.path.read_text(), BEFORE)
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.tasks.get_task("workspace-task").state, TaskState.WAITING_APPROVAL)
        self.assertEqual(self.tasks.get_task("other-task").state, TaskState.WAITING_APPROVAL)

    def test_malformed_success_evidence_after_write_is_unknown(self):
        proposal = self.prepare()
        self.client.override_result = {"status": "applied"}
        with self.assertRaises(TaskExecutionUnknown):
            self.service.execute(proposal, self.approval(proposal))
        self.assertEqual(self.path.read_text(), AFTER)
        self.assertEqual(self.effect(proposal).status, EffectStatus.UNKNOWN)
        self.assertEqual(self.tasks.get_task("workspace-task").state, TaskState.FAILED)

    def test_restart_does_not_replay_a_write_with_lost_acknowledgement(self):
        proposal = self.prepare()
        self.client.lose_result = True
        with self.assertRaises(TaskExecutionUnknown):
            self.service.execute(proposal, self.approval(proposal))
        self.store.close()
        self.store = SQLiteEventStore(Path(self.temp.name) / "ledger.sqlite")
        self.tasks = TaskOrchestrator(self.store)
        self.artifacts = WorkspaceReviewStore(Path(self.temp.name) / "reviews")
        self.service = WorkspaceTaskService(
            self.tasks, self.client, self.capabilities, review_store=self.artifacts,
        )
        with self.assertRaises((TaskExecutionError, DispatchDenied, ValueError)):
            self.service.execute(proposal, self.approval(proposal))
        self.assertEqual(self.path.read_text(), AFTER)
        self.assertEqual(len(self.client.calls), 1)
        self.assertEqual(self.effect(proposal).status, EffectStatus.UNKNOWN)

    def test_preview_and_file_contents_do_not_enter_task_or_effect_ledger(self):
        secret_before = "SECRET_SOURCE_BEFORE_9284\n"
        secret_after = "SECRET_SOURCE_AFTER_6745\n"
        self.path.write_text(secret_before)
        proposal = self.prepare(replacement=secret_after)
        self.service.execute(proposal, self.approval(proposal))
        payloads = [canonical_json(e.payload) for stream in (
            "task:workspace-task", proposal.action.stream_id,
        ) for e in self.store.verify_stream(stream)]
        serialized = "\n".join(payloads)
        self.assertNotIn(secret_before.strip(), serialized)
        self.assertNotIn(secret_after.strip(), serialized)
        self.assertNotIn(proposal.preview.unified_diff, serialized)

    def test_retained_review_can_resume_after_host_store_reopens(self):
        proposal = self.prepare()
        self.store.close()
        self.store = SQLiteEventStore(Path(self.temp.name) / "ledger.sqlite")
        self.tasks = TaskOrchestrator(self.store)
        self.artifacts = WorkspaceReviewStore(Path(self.temp.name) / "reviews")
        self.service = WorkspaceTaskService(
            self.tasks, self.client, self.capabilities, review_store=self.artifacts,
        )
        result = self.service.execute(proposal, self.approval(proposal))
        self.assertEqual(result.task.state, TaskState.COMPLETED)
        self.assertEqual(self.path.read_text(), AFTER)

    def test_concurrent_services_cannot_dispatch_one_pending_change_twice(self):
        proposal = self.prepare()
        approved = self.approval(proposal)
        barrier = threading.Barrier(2)
        second_store = SQLiteEventStore(Path(self.temp.name) / "ledger.sqlite")
        second_tasks = TaskOrchestrator(second_store)
        second_service = WorkspaceTaskService(
            second_tasks, self.client, self.capabilities, review_store=self.artifacts,
        )
        original_first = self.store.append_batch
        original_second = second_store.append_batch

        def synchronized(original):
            def append_batch(events, **kwargs):
                if any(event.event_type == "workspace.worker_claimed" for event in events):
                    barrier.wait(timeout=5)
                return original(events, **kwargs)
            return append_batch

        def execute(service):
            try:
                return service.execute(proposal, approved).status
            except (TaskExecutionError, DispatchDenied, ConcurrentAppendError, ValueError):
                return "denied"

        try:
            with patch.object(self.store, "append_batch", side_effect=synchronized(original_first)), \
                    patch.object(second_store, "append_batch", side_effect=synchronized(original_second)), \
                    ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(execute, (self.service, second_service)))
            self.assertCountEqual(results, ["applied", "denied"])
            self.assertEqual(len(self.client.calls), 1)
            self.assertEqual(self.path.read_text(), AFTER)
            self.assertEqual(self.effect(proposal).status, EffectStatus.SUCCEEDED)
        finally:
            second_store.close()


if __name__ == "__main__":
    unittest.main()
