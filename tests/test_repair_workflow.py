"""Workflow contracts use local Git, two SQLite connections and real effect gates."""

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest

from aetheros.capabilities import CapabilityRegistry
from aetheros.delivery import DeliveryArtifactStore
from aetheros.effects.gateway import DispatchDenied
from aetheros.harness import HarnessSpec
from aetheros.integrations.github import GitHubConnector, GitHubIssueClient
from aetheros.integrations.hermes.completion import MODEL, Provider
from aetheros.ledger import ConcurrentAppendError, SQLiteEventStore
from aetheros.ledger.models import canonical_json
from aetheros.security.approval import ApprovalRequest, decide
from aetheros.tasks import TaskExecutionError, TaskExecutionUnknown, TaskOrchestrator
from aetheros.tasks.github_delivery import GitHubDeliveryService
from aetheros.tasks.github_issue import GitHubIssueService
from aetheros.tasks.proposal_run import propose
from aetheros.tasks.repair import RepairWorkflow
from aetheros.tasks.test_execution import TestExecutionService
from aetheros.tasks.workspace import WorkspaceTaskService
from aetheros.tasks.workspace_review_store import WorkspaceReviewStore
from aetheros.testing.evidence import TestEvidenceStore
from aetheros.testing.snapshot import SnapshotStore
from aetheros.workspaces.files import WorkspaceSpec
from aetheros.evaluation import TASKS
from scripts.ci.github_fixture import GitHubFixture
from test_proposal_run import LocalRuntime
from test_test_execution import ControlledBackend, FileClient


def expiry():
    return datetime.now(timezone.utc) + timedelta(minutes=5)


def consent(proposal, approved=True):
    return decide(proposal.approval_request, actor_id="owner",
                  action_digest=proposal.action.action_digest, approve=approved)


class RepairFixture(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.case = TASKS["config"]
        self.files = {self.case.path: self.case.before, "tests/__init__.py": "",
                      "tests/test_contract.py": self.case.dev_tests}
        self.fixture = GitHubFixture(self.root / "git", self.files)
        self.fixture.issues[13].update(title="Config override", body=self.case.issue)
        args = (self.fixture.repository_full_name, self.fixture.repository_id, self.fixture)
        self.connector = GitHubConnector(*args)
        self.client = GitHubIssueClient(*args)
        self.base = self.connector.read_base("main", tuple(self.files))
        self.harness = HarnessSpec("review", "Propose one fix.", model_route="offline-fixture-v1")
        self.runtime = LocalRuntime()
        self.backend = ControlledBackend()
        self.inputs = []
        self.provider = Provider(self.respond)
        self.store = self.connection()
        self.flow = self.workflow(self.store)
        self.stage("first")

    def connection(self):
        return self.enterContext(SQLiteEventStore(self.root / "ledger"))

    def workflow(self, store, **options):
        from aetheros.tasks.proposal_store import CandidateStore

        issues = GitHubIssueService(TaskOrchestrator(store),
                                    DeliveryArtifactStore(self.root / "issues"), self.client)
        return RepairWorkflow(
            issues, CandidateStore(self.root / "candidates"), self.base, harness=self.harness,
            owner="owner", request_id="client-click", issue_number=13, case_id="config",
            image_id=self.runtime.image_id, **options,
        )

    def stage(self, name):
        root = self.root / name
        for path, body in self.files.items():
            target = root / path
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_text(body)
        workspace = WorkspaceSpec(root, ("solution.py",), name,
                                  read_only_paths=("tests/__init__.py", "tests/test_contract.py"))
        client = FileClient(workspace)
        capabilities = CapabilityRegistry()
        manifest = workspace.manifest
        digest = "sha256:" + manifest.digest
        capabilities.review(manifest, approval=decide(
            ApprovalRequest("cap", "owner", digest), actor_id="owner",
            action_digest=digest, approve=True))
        capabilities.pin(client.session_id, manifest)
        tasks = TaskOrchestrator(self.store)
        reviews = WorkspaceReviewStore(self.root / "reviews")
        self.editor = WorkspaceTaskService(tasks, client, capabilities, review_store=reviews)
        self.tests = TestExecutionService(
            tasks, SnapshotStore(self.root / "snapshots"), TestEvidenceStore(self.root / "evidence"),
            self.backend, workspace=workspace, review_store=reviews,
        )

    async def respond(self, body):
        goal = json.loads(json.loads(body)["messages"][-1]["content"])
        self.inputs.append(goal["input"])
        reply = dict(goal["reply"], replacement=self.answer, explanation="Correct the fallback")
        return canonical_json({"model": MODEL, "choices": [{"finish_reason": "stop",
            "message": {"role": "assistant", "content": canonical_json(reply)}}]}).encode()

    def prepare(self, *, retry=False, good=False):
        self.answer = self.case.equivalent if good else self.case.first
        self.flow.begin(self.tests, repair=retry)
        asyncio.run(self.flow.submit(self.runtime, self.provider))
        return self.flow.prepare_edit(self.editor, expires_at=expiry())

    def edited(self, edit):
        self.editor.execute(edit, consent(edit))
        return self.tests.prepare(edit.task_id, harness=self.harness, expires_at=expiry())

    def outcome(self, test, *, good=False, malformed=False):
        self.backend.status = "passed" if good else "failed"
        values = [False, 0, "default"] if good else [True, 1, "default"]
        raw = canonical_json({"case": "config:development:1", "values": values}) + "\n"
        self.backend.override = lambda r: replace(r, stdout="OK\n" if malformed else raw)
        self.tests.execute(test, consent(test))
        return self.flow.settle(self.tests)

    def delivery(self, test):
        delivery = GitHubDeliveryService(
            self.tests, DeliveryArtifactStore(self.root / "plans"),
            DeliveryArtifactStore(self.root / "results"), self.connector,
            issue_service=self.flow.issues,
        )
        return delivery.prepare(
            test.run_id, harness=self.harness, base_branch="main", title="Fix config",
            body="Reviewed config", commit_message="fix config", author_name="AetherOS",
            author_email="dev@example.invalid", expires_at=expiry(),
        )

class RepairWorkflowTests(RepairFixture):
    def test_repair_uses_original_source_and_new_decisions_only_after_confirmed_failure(self):
        first = self.prepare()
        original = self.edited(first)
        self.assertEqual(self.outcome(original), "repairable")
        self.assertEqual(self.fixture.mutation_count, 0)
        with self.assertRaises(TaskExecutionError):
            self.delivery(original)
        with self.assertRaises(TaskExecutionError):
            self.flow.begin(self.tests, repair=True)
        self.stage("second")
        second = self.prepare(retry=True, good=True)
        self.assertNotEqual(first.task_id, second.task_id)
        self.assertEqual([i["source"] for i in self.inputs], [self.case.before] * 2)
        self.assertEqual(self.inputs[1]["repair"]["previous_replacement"], self.case.first)
        self.assertEqual(self.inputs[1]["repair"]["feedback_codes"],
                         ["config_explicit_false", "config_preserve_zero"])
        self.assertNotIn("PRIVATE_TEST_OUTPUT", canonical_json(self.inputs))
        self.assertNotIn("independent", canonical_json(self.inputs))
        with self.assertRaises(DispatchDenied):
            self.editor.execute(second, consent(first))
        test = self.edited(second)
        with self.assertRaises(DispatchDenied):
            self.tests.execute(test, consent(original))
        self.assertEqual(self.outcome(test, good=True), "passed")
        self.assertEqual(self.delivery(test).plan.base.commit_sha, self.base.commit_sha)
        with self.assertRaises(TaskExecutionError):
            self.delivery(test)
        self.assertEqual(len(self.backend.calls), 2)
        self.assertEqual((self.root / "first/solution.py").read_text(), self.case.first)
        self.assertEqual(self.flow.begin(self.tests, repair=True), second.task_id)
        with self.assertRaises(TaskExecutionError):
            asyncio.run(self.flow.submit(self.runtime, self.provider))

    def test_crash_after_settlement_recovers_before_review_without_calling_twice(self):
        task_id = self.flow.begin(self.tests)
        self.answer = self.case.reference
        asyncio.run(self.flow.submit(self.runtime, self.provider))
        self.flow = self.workflow(self.connection())
        self.assertEqual(self.flow.begin(self.tests), task_id)
        with self.assertRaises((ConcurrentAppendError, TaskExecutionError)):
            asyncio.run(self.flow.submit(self.runtime, self.provider))
        edit = self.flow.prepare_edit(self.editor, expires_at=expiry())
        self.assertEqual(edit.preview.edit.replacement, self.answer)
        self.assertEqual(self.runtime.calls, 1)
        self.assertEqual(self.flow.prepare_edit(self.editor, expires_at=expiry()).action.action_digest,
                         edit.action.action_digest)
        self.editor.execute(edit, consent(edit, False))
        self.assertEqual(self.flow.settle(self.tests), "denied")
        self.assertEqual(len(self.backend.calls), 0)

    def test_no_second_repair_even_after_another_verified_failure(self):
        self.assertEqual(self.outcome(self.edited(self.prepare())), "repairable")
        self.stage("second")
        self.assertEqual(self.outcome(self.edited(self.prepare(retry=True))), "exhausted")
        self.stage("third")
        with self.assertRaises(TaskExecutionError):
            self.flow.begin(self.tests, repair=True)
        self.assertEqual(len(self.inputs), 2)

    def test_one_request_budget_and_request_id_cannot_be_reset(self):
        self.flow = self.workflow(self.store, max_requests=1)
        self.assertEqual(self.outcome(self.edited(self.prepare())), "exhausted")
        self.stage("second")
        with self.assertRaises(TaskExecutionError):
            self.workflow(self.connection()).begin(self.tests, repair=True)
        self.assertEqual(self.runtime.calls, 1)

    def test_transcript_without_confirmed_values_cannot_unlock_delivery(self):
        test = self.edited(self.prepare(good=True))
        self.assertEqual(self.outcome(test, good=True, malformed=True), "invalid")
        with self.assertRaises(TaskExecutionError):
            self.delivery(test)
        self.assertEqual(self.fixture.mutation_count, 0)

    def test_denied_test_cannot_be_replaced_or_repaired(self):
        edit = self.prepare()
        test = self.edited(edit)
        self.tests.execute(test, consent(test, False))
        with self.assertRaises(TaskExecutionError):
            self.tests.prepare(edit.task_id, harness=self.harness, expires_at=expiry())
        self.assertEqual(self.flow.settle(self.tests), "denied")
        self.assertEqual(len(self.backend.calls), 0)
        self.stage("second")
        with self.assertRaises(TaskExecutionError):
            self.flow.begin(self.tests, repair=True)

    def test_unknown_result_is_never_replayed(self):
        test = self.edited(self.prepare())
        self.backend.lose_ack = True
        with self.assertRaises(TaskExecutionUnknown):
            self.tests.execute(test, consent(test))
        self.assertEqual(self.flow.settle(self.tests), "unknown")
        self.stage("second")
        with self.assertRaises(TaskExecutionError):
            self.flow.begin(self.tests, repair=True)
        self.assertEqual(len(self.backend.calls), 1)

    def test_changed_development_driver_fail_closed(self):
        edit = self.prepare()
        self.editor.execute(edit, consent(edit))
        (self.root / "first/tests/test_contract.py").write_text("pass")
        with self.assertRaises(TaskExecutionError):
            self.tests.prepare(edit.task_id, harness=self.harness, expires_at=expiry())
        self.assertEqual(self.backend.calls, [])

    def test_issue_drift_prevents_repair(self):
        self.assertEqual(self.outcome(self.edited(self.prepare())), "repairable")
        self.fixture.issues[13]["body"] += " changed"
        self.stage("second")
        with self.assertRaises(TaskExecutionError):
            self.flow.begin(self.tests, repair=True)
        self.assertEqual(self.runtime.calls, 1)

    def test_no_unmanaged_edit_or_paid_route_for_a_repair_child(self):
        task = self.flow.begin(self.tests)
        with self.assertRaises(TaskExecutionError):
            self.editor.prepare(task, harness=self.harness, path=self.case.path,
                                replacement=self.case.reference, expires_at=expiry())
        with self.assertRaises(TaskExecutionError):
            asyncio.run(self.flow.submit(self.runtime, Provider(self.respond, live=True)))
        with self.assertRaises(TaskExecutionError):
            asyncio.run(propose(self.store, self.flow.context(), harness=self.harness,
                                runtime=self.runtime, provider=self.provider, budget=self.flow.budget))
        self.assertEqual(self.runtime.calls, 0)

    def test_generic_runtime_cannot_spend_another_slot(self):
        from test_phase1_orchestrator import FakeRuntime

        task_id = self.flow.begin(self.tests)
        runtime = FakeRuntime()
        tasks = TaskOrchestrator(self.store, runtime)
        with self.assertRaises(TaskExecutionError):
            asyncio.run(tasks.execute_task(task_id, harness=self.harness))
        self.assertEqual(runtime.requests, [])
        self.assertEqual(tasks.get_task(task_id).state.value, "created")

    def test_lost_edit_ack_is_unknown_even_if_the_write_succeeded(self):
        edit = self.prepare()
        invoke = self.editor.client.invoke

        def lose_ack(*args, **kwargs):
            invoke(*args, **kwargs)
            raise TimeoutError()

        self.editor.client.invoke = lose_ack
        with self.assertRaises(TaskExecutionUnknown):
            self.editor.execute(edit, consent(edit))
        self.assertEqual((self.root / "first/solution.py").read_text(), self.case.first)
        self.assertEqual(self.flow.settle(self.tests), "unknown")
        self.assertEqual(self.backend.calls, [])

    def test_input_over_budget_closes_without_a_runtime_request(self):
        from aetheros.integrations.hermes.completion import AdmissionError, ProposalBudget

        self.flow = self.workflow(self.store, budget=ProposalBudget(request_bytes=1))
        self.flow.begin(self.tests)
        with self.assertRaisesRegex(AdmissionError, "input_budget"):
            asyncio.run(self.flow.submit(self.runtime, self.provider))
        terminal = self.store.verify_stream(self.flow.stream)[-1]
        self.assertEqual(terminal.event_type, "repair.closed")
        self.assertEqual(terminal.payload["outcome"], "input_budget")
        self.assertEqual(self.runtime.calls, 0)
        with self.assertRaises(TaskExecutionError):
            asyncio.run(self.flow.submit(self.runtime, self.provider))

    def test_private_root_is_pinned_at_intake_even_on_direct_submit(self):
        from aetheros.tasks.proposal_store import CandidateStore

        self.flow.begin(self.tests)
        self.answer = self.case.equivalent
        unsafe = CandidateStore(self.tests.workspace.root / "private")
        with self.assertRaises(TaskExecutionError):
            asyncio.run(replace(self.flow, candidates=unsafe).submit(self.runtime, self.provider))
        self.assertEqual(self.runtime.calls, 0)
        self.assertEqual(list(unsafe.root.iterdir()), [])

    def test_direct_proposal_and_review_cannot_skip_issue_check(self):
        self.flow.begin(self.tests)
        self.answer = self.case.reference
        context = self.flow.context()
        head = self.store.verify_stream(self.flow.stream)[-1].event_hash
        with self.assertRaises(TaskExecutionError):
            asyncio.run(propose(self.store, context, harness=self.harness, runtime=self.runtime,
                                provider=self.provider, budget=self.flow.budget,
                                candidate_store=self.flow.candidates, expected_heads={self.flow.stream: head}))
        result = asyncio.run(self.flow.submit(self.runtime, self.provider))
        self.fixture.issues[13]["state"] = "closed"
        with self.assertRaises(TaskExecutionError):
            self.editor.prepare_candidate(context, result.candidate,
                                          harness=self.harness, expires_at=expiry())
        with self.assertRaises(TaskExecutionError):
            self.flow.prepare_edit(self.editor, expires_at=expiry())
        self.assertEqual(self.runtime.calls, 1)

    def test_summary_replays_counts_and_limits_without_filling_in_missing_usage(self):
        self.assertEqual(self.outcome(self.edited(self.prepare())), "repairable")
        self.stage("another")
        final = self.edited(self.prepare(retry=True, good=True))
        self.assertEqual(self.outcome(final, good=True), "passed")
        self.delivery(final)
        summary = self.workflow(self.connection()).summary()
        self.assertEqual(summary["status"], "delivery_prepared")
        self.assertEqual([row["outcome"] for row in summary["rounds"]], ["repairable", "passed"])
        self.assertEqual(summary["final_test_run_id"], final.run_id)
        self.assertEqual(summary["provider_attempts"], 2)
        self.assertEqual(summary["live_attempts"], 0)
        self.assertEqual(summary["limits"]["requests"], 2)
        self.assertEqual(summary["limits"]["output_tokens"], 2048)
        self.assertIsNone(summary["total_tokens"])
        self.assertIsNone(summary["estimated_micro_usd"])
        self.assertIsNone(summary["billed_cost"])
        public = canonical_json(summary)
        for private in ("PRIVATE", "def resolve", str(self.root), self.case.issue):
            self.assertNotIn(private, public)

    def test_summary_distinguishes_an_unsettled_reservation_from_no_calls(self):
        self.flow.begin(self.tests)
        self.answer = self.case.reference
        from unittest.mock import patch

        with patch.object(self.store, "append", side_effect=RuntimeError("lost settlement")), \
                self.assertRaises(RuntimeError):
            asyncio.run(self.flow.submit(self.runtime, self.provider))
        summary = self.flow.summary()
        self.assertEqual(summary["status"], "unconfirmed")
        self.assertIsNone(summary["provider_attempts"])
        self.assertIsNone(summary["final_test_run_id"])
        self.assertEqual(summary["reserved_slots"], 1)
        self.assertEqual(self.runtime.calls, 1)

    def test_first_snapshot_must_still_match_the_original_test_receipt(self):
        test = self.edited(self.prepare())
        self.assertEqual(self.outcome(test), "repairable")
        other = replace(test.snapshot, workspace_digest="1" * 64)
        manifest = test.snapshot.root.parent / "manifest.json"
        manifest.write_text(canonical_json({
            "snapshot": other.to_dict(), "snapshot_digest": other.digest,
        }) + "\n")
        self.assertEqual(self.tests.snapshots.load(test.run_id), other)
        self.stage("second")
        with self.assertRaises(TaskExecutionError):
            self.flow.begin(self.tests, repair=True)
        self.assertEqual(len(self.store.verify_stream(self.flow.stream)), 3)
