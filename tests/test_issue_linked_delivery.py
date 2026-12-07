"""Issue-to-delivery provenance and freshness boundary contracts."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from aetheros.capabilities import CapabilityRegistry
from aetheros.delivery.artifacts import DeliveryArtifactStore
from aetheros.effects import EffectCoordinator, EffectStatus
from aetheros.effects.gateway import DispatchDenied
from aetheros.harness import HarnessSpec
from aetheros.integrations.github import GitHubConnector, GitHubIssueClient
from aetheros.ledger import EventAppend, SQLiteEventStore
from aetheros.ledger.models import canonical_json
from aetheros.security.approval import ApprovalRequest, decide
from aetheros.tasks import TaskExecutionError, TaskExecutionUnknown, TaskOrchestrator
from aetheros.tasks.github_delivery import GitHubDeliveryService, _decode
from aetheros.tasks.github_issue import GitHubIssueService
from aetheros.tasks.test_execution import TestExecutionService
from aetheros.tasks.workspace import WorkspaceTaskService
from aetheros.tasks.workspace_review_store import WorkspaceReviewStore
from aetheros.testing.evidence import TestEvidenceStore
from aetheros.testing.snapshot import SnapshotStore
from aetheros.workspaces.files import WorkspaceSpec
from scripts.ci.github_fixture import GitHubFixture
import test_test_execution as testing_fixture


class IssueLinkedDeliveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "tests").mkdir()
        files = {
            "example.py": testing_fixture.BEFORE,
            "tests/__init__.py": "",
            "tests/test_example.py": (
                "import unittest\nfrom example import add\n"
                "class Addition(unittest.TestCase):\n"
                "    def test_add(self): self.assertEqual(add(2, 3), 5)\n"
            ),
        }
        for path, content in files.items():
            (self.source / path).write_text(content)
        workspace = WorkspaceSpec(self.source, tuple(sorted(files)), "issue-linked-tests")
        self.store = SQLiteEventStore(self.root / "ledger.sqlite")
        self.addCleanup(self.store.close)
        self.tasks = TaskOrchestrator(self.store)
        self.harness = HarnessSpec("issue-delivery", "Review the host-selected correction.")
        self.remote = GitHubFixture(self.root / "remote", files)
        self.connector = GitHubConnector("fixture/agent-project", 4242, self.remote)
        client = GitHubIssueClient("fixture/agent-project", 4242, self.remote)
        self.issues = GitHubIssueService(
            self.tasks, DeliveryArtifactStore(self.root / "issues"), client,
        )
        self.binding = self.issues.create_task(
            13, user_id="owner", goal="Fix addition", harness=self.harness, task_id="issue-edit",
        )
        reviews = WorkspaceReviewStore(self.root / "reviews")
        editor_client = testing_fixture.FileClient(workspace)
        capabilities = CapabilityRegistry()
        manifest = workspace.manifest
        request = ApprovalRequest("capability", "owner", "sha256:" + manifest.digest)
        capabilities.review(manifest, approval=decide(
            request, actor_id="owner", action_digest=request.action_digest, approve=True,
        ))
        capabilities.pin(editor_client.session_id, manifest)
        editor = WorkspaceTaskService(self.tasks, editor_client, capabilities, review_store=reviews)
        edit = editor.prepare(
            self.binding.task_id, harness=self.harness, path="example.py",
            replacement=testing_fixture.AFTER, expires_at=self.expiry(),
        )
        editor.execute(edit, self.approve(edit))
        self.tests = TestExecutionService(
            self.tasks, SnapshotStore(self.root / "snapshots"),
            TestEvidenceStore(self.root / "evidence"), testing_fixture.ControlledBackend(),
            workspace=workspace, review_store=reviews,
        )
        self.test = self.tests.prepare(
            self.binding.task_id, harness=self.harness, expires_at=self.expiry(),
        )
        self.tests.execute(self.test, self.approve(self.test))
        self.reviews = DeliveryArtifactStore(self.root / "delivery-reviews")
        self.results = DeliveryArtifactStore(self.root / "delivery-results")
        self.service = GitHubDeliveryService(
            self.tests, self.reviews, self.results, self.connector, issue_service=self.issues,
        )

    @staticmethod
    def expiry():
        return datetime.now(timezone.utc) + timedelta(minutes=5)

    @staticmethod
    def approve(proposal, approved=True):
        request = proposal.approval_request
        return decide(request, actor_id=request.user_id,
                      action_digest=request.action_digest, approve=approved)

    def prepare(self):
        return self.service.prepare(
            self.test.run_id, harness=self.harness, base_branch="main",
            title="Fix reviewed addition", body="HOST_PR_TEXT", commit_message="Fix addition",
            author_name="AetherOS fixture", author_email="fixture@example.invalid",
            expires_at=self.expiry(),
        )

    def effect(self, proposal):
        return EffectCoordinator(self.store).get(proposal.action.stream_id, proposal.run_id)

    def test_v2_review_binds_issue_and_tests_without_promoting_source_text(self):
        proposal = self.prepare()
        source = proposal.action.arguments["source"]
        self.assertEqual(source["issue"], self.binding.reference)
        self.assertEqual(proposal.action.scope.approver_id, "owner")
        self.assertEqual(self.remote.mutation_count, 0)
        artifact = self.reviews.load(proposal.run_id, expected_digest=proposal.review_digest)
        self.assertEqual(artifact.payload["version"], 2)
        self.assertIn(self.binding.issue.url, proposal.plan.body)
        self.assertIn(self.binding.issue.digest, proposal.plan.body)
        self.assertIn(source["test_evidence_digest"], proposal.plan.body)
        self.assertNotIn("Closes #", proposal.plan.body)
        streams = (self.binding.stream_id, self.tasks.stream_id(self.binding.task_id),
                   self.service.stream_id(proposal.run_id), proposal.action.stream_id)
        ledger = canonical_json([event.payload for stream in streams
                                 for event in self.store.verify_stream(stream)])
        for private in ("PRIVATE_ISSUE_TITLE", "PRIVATE_ISSUE_BODY", "untrusted-reporter"):
            self.assertNotIn(private, ledger)
            self.assertNotIn(private, proposal.plan.body)
        stored = self.issues.artifacts.load(self.binding.artifact_id,
                                           expected_digest=self.binding.artifact_digest)
        self.assertIn("PRIVATE_ISSUE_BODY", stored.payload["issue"]["body"])

    def test_bound_task_cannot_silently_fall_back_to_v1(self):
        self.service.issues = None
        with self.assertRaises(TaskExecutionError):
            self.prepare()
        self.assertEqual(self.remote.mutation_count, 0)

    def test_repository_retarget_rejected_before_remote_read(self):
        self.service.connector = GitHubConnector("fixture/other", 4243, self.remote)
        calls = len(self.remote.calls)
        with self.assertRaises(DispatchDenied):
            self.prepare()
        self.assertEqual(len(self.remote.calls), calls)

    def test_issue_change_before_prepare_cannot_create_review(self):
        self.remote.issues[13]["body"] += "\nChanged after intake"
        with self.assertRaises(TaskExecutionError):
            self.prepare()
        self.assertEqual(self.remote.mutation_count, 0)

    def test_issue_close_or_revision_change_before_claim_has_zero_writes(self):
        proposal = self.prepare()
        for field, value in (("state", "closed"), ("updated_at", "2026-12-05T00:00:00Z")):
            old = self.remote.issues[13][field]
            self.remote.issues[13][field] = value
            with self.subTest(field=field), self.assertRaises(TaskExecutionError):
                self.service.execute(proposal, self.approve(proposal))
            self.assertEqual(self.remote.mutation_count, 0)
            self.assertEqual(self.effect(proposal).status, EffectStatus.INTENT_RECORDED)
            kinds = [e.event_type for e in self.store.verify_stream(self.service.stream_id(proposal.run_id))]
            self.assertNotIn("github.claimed", kinds)
            self.remote.issues[13][field] = old

    def test_mid_attempt_issue_change_stops_next_mutation_and_never_replays(self):
        proposal = self.prepare()

        def change_after_blob(method, path, payload, response):
            if method == "POST" and path.endswith("/git/blobs"):
                self.remote.issues[13]["title"] = "Changed source revision"
            return response

        self.remote.response_hook = change_after_blob
        with self.assertRaises(TaskExecutionUnknown):
            self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.remote.mutation_count, 1)
        self.assertEqual(self.effect(proposal).status, EffectStatus.UNKNOWN)
        result = self.service.read_result(proposal.run_id)
        self.assertEqual(result.status, "unknown")
        self.assertEqual(len(self.store.verify_stream(self.service.steps_stream_id(proposal.run_id))), 2)
        with self.assertRaises(TaskExecutionError):
            self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.remote.mutation_count, 1)

    def test_every_mutation_has_a_new_issue_observation(self):
        proposal = self.prepare()
        reads = []

        def capture(method, path, payload):
            if method == "POST":
                reads.append(sum(call["method"] == "GET" and call["path"].endswith("/issues/13")
                                 for call in self.remote.calls))

        self.remote.before_request = capture
        self.assertEqual(self.service.execute(proposal, self.approve(proposal)).status, "published")
        self.assertEqual(len(reads), 5)
        self.assertEqual([b - a for a, b in zip(reads, reads[1:])], [1, 1, 1, 1])

    def test_own_pr_timeline_change_does_not_reclassify_completed_publication(self):
        proposal = self.prepare()

        def own_pr_side_effect(method, path, payload, response):
            if method == "POST" and path.endswith("/pulls"):
                self.remote.issues[13]["updated_at"] = "2026-12-05T00:00:00Z"
            return response

        self.remote.response_hook = own_pr_side_effect
        result = self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(result.status, "published")
        self.assertEqual(self.remote.mutation_count, 5)
        self.assertEqual(self.service.read_result(proposal.run_id), result)

    def test_offline_restore_and_decision_do_not_refresh_issue(self):
        proposal = self.prepare()
        self.remote.issues[13]["state"] = "closed"
        with patch.object(self.remote, "request", side_effect=AssertionError("unexpected HTTP")):
            restored = self.service.restore(proposal.run_id)
            self.assertEqual(restored, proposal)
            receipt = self.approve(restored)
            self.service.record_decision(restored, receipt)
            self.assertEqual(self.service.decision(restored.run_id), receipt)

    def test_denial_remains_offline_when_issue_changes(self):
        proposal = self.prepare()
        self.remote.issues[13]["body"] = "Now different"
        with patch.object(self.remote, "request", side_effect=AssertionError("unexpected HTTP")):
            result = self.service.execute(proposal, self.approve(proposal, False))
            self.assertEqual(result.status, "denied")
            self.assertEqual(self.service.read_result(proposal.run_id), result)
        self.assertEqual(self.remote.mutation_count, 0)

    def test_success_receipt_binds_issue_and_historical_read_needs_no_issue_service(self):
        proposal = self.prepare()
        original = self.store.verify_stream(self.binding.stream_id)
        result = self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(result.status, "published")
        report = self.results.load(proposal.run_id, expected_digest=result.evidence_digest).payload
        self.assertEqual(report["version"], 2)
        self.assertEqual(report["issue"], self.binding.reference)
        summary = self.store.verify_stream(self.service.stream_id(proposal.run_id))[-1].payload
        self.assertEqual(summary["issue_digest"], self.binding.issue.digest)
        self.assertEqual(self.store.verify_stream(self.binding.stream_id), original)
        self.remote.issues[13]["state"] = "closed"
        historical = GitHubDeliveryService(self.tests, self.reviews, self.results, self.connector)
        with patch.object(self.remote, "request", side_effect=AssertionError("unexpected HTTP")):
            self.assertEqual(historical.read_result(proposal.run_id), result)

    def test_issue_client_policy_drift_prevents_restore_without_http(self):
        proposal = self.prepare()
        self.issues.client = GitHubIssueClient("fixture/other", 4243, self.remote)
        calls = len(self.remote.calls)
        with self.assertRaises(DispatchDenied):
            self.service.restore(proposal.run_id)
        self.assertEqual(len(self.remote.calls), calls)
        self.assertEqual(self.remote.mutation_count, 0)

    def test_additional_binding_event_invalidates_pending_delivery(self):
        proposal = self.prepare()
        self.store.append_batch([
            EventAppend(self.binding.stream_id, "github.issue_bound", "host", {}),
        ], expected_heads={self.binding.stream_id: self.binding.ledger_head})
        with self.assertRaises(TaskExecutionError):
            self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.remote.mutation_count, 0)

    def test_current_issue_cannot_replace_durable_binding(self):
        proposal = self.prepare()
        substituted = replace(self.binding, user_id="untrusted-reporter")
        with patch.object(self.issues, "read", return_value=substituted):
            with self.assertRaises(DispatchDenied):
                self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.remote.mutation_count, 0)

    def test_v2_decoder_rejects_downgrade_and_misbound_source_reference(self):
        proposal = self.prepare()
        stored = self.reviews.load(proposal.run_id, expected_digest=proposal.review_digest)
        original = json.loads(canonical_json(stored.payload))
        mutations = [
            lambda value: value.update(version=1),
            lambda value: value["action"]["arguments"]["source"].pop("issue"),
            lambda value: value["action"]["arguments"]["source"]["issue"].update(user_id="other"),
            lambda value: value["action"]["arguments"]["source"]["issue"].update(repository_id=4243),
            lambda value: value["action"]["arguments"]["source"]["issue"].update(issue_digest="a" * 64),
            lambda value: value["action"]["arguments"]["source"]["issue"].update(extra="unexpected"),
        ]
        for mutate in mutations:
            value = json.loads(json.dumps(original))
            mutate(value)
            with self.subTest(payload=value["version"]), self.assertRaises(TaskExecutionError):
                _decode(value, proposal.review_digest)

    def test_issue_store_inside_workspace_or_different_ledger_is_rejected(self):
        other = SQLiteEventStore(self.root / "other.sqlite")
        self.addCleanup(other.close)
        wrong = GitHubIssueService(TaskOrchestrator(other), self.issues.artifacts, self.issues.client)
        with self.assertRaises(ValueError):
            GitHubDeliveryService(self.tests, self.reviews, self.results, self.connector,
                                  issue_service=wrong)
        embedded = GitHubIssueService(self.tasks, DeliveryArtifactStore(self.source / "private"),
                                     self.issues.client)
        with self.assertRaises(ValueError):
            GitHubDeliveryService(self.tests, self.reviews, self.results, self.connector,
                                  issue_service=embedded)


if __name__ == "__main__":
    unittest.main()
