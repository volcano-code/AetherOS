"""One-shot delivery workflow contracts; no provider credentials or live writes."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import threading
import unittest
from unittest.mock import patch

from aetheros.delivery.artifacts import DeliveryArtifactError, DeliveryArtifactStore
from aetheros.effects import EffectCoordinator, EffectStatus
from aetheros.effects.gateway import DispatchDenied
from aetheros.harness import HarnessSpec
from aetheros.integrations.github import GitHubConnector
from aetheros.ledger import ConcurrentAppendError, SQLiteEventStore
from aetheros.ledger.models import canonical_json
from aetheros.tasks import TaskExecutionError, TaskExecutionUnknown, TaskOrchestrator
from aetheros.tasks.github_delivery import GitHubDeliveryService
from aetheros.tasks.test_execution import TestExecutionService
from aetheros.testing.snapshot import SnapshotError
from scripts.ci.github_fixture import GitHubFixture
import test_test_execution as testing_fixture


class GitHubDeliveryWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.fixture = testing_fixture.TestExecutionWorkflowTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.root = self.fixture.root
        self.store = self.fixture.store
        self.tests = self.fixture.service
        self.tasks = self.fixture.tasks
        self.harness = self.fixture.harness
        self.test = self.fixture.prepare()
        self.tests.execute(self.test, self.fixture.approve(self.test))
        self.files = {
            item.path: (testing_fixture.BEFORE if item.path == "example.py" else
                        (self.fixture.source / item.path).read_text())
            for item in self.test.snapshot.files
        }
        self.files["unrelated/keep.txt"] = "not in test snapshot; preserve this file\n"
        self.remote = GitHubFixture(self.root / "remote", self.files)
        self.connector = GitHubConnector(
            "fixture/agent-project", 4242, transport=self.remote,
        )
        self.reviews = DeliveryArtifactStore(self.root / "delivery-reviews")
        self.results = DeliveryArtifactStore(self.root / "delivery-results")
        self.service = GitHubDeliveryService(self.tests, self.reviews, self.results, self.connector)

    def prepare(self, **kwargs):
        defaults = {
            "harness": self.harness, "base_branch": "main", "title": "Fix tested addition",
            "body": "PRIVATE_PR_TEXT_SENTINEL", "commit_message": "Fix addition after tests",
            "author_name": "AetherOS fixture", "author_email": "fixture@example.invalid",
            "expires_at": datetime.now(timezone.utc) + timedelta(minutes=5),
        }
        defaults.update(kwargs)
        return self.service.prepare(defaults.pop("test_run_id", self.test.run_id), **defaults)

    def approve(self, proposal, approved=True):
        return self.fixture.approve(proposal, approved)

    def effect(self, proposal):
        return EffectCoordinator(self.store).get(proposal.action.stream_id, proposal.run_id)

    def test_prepare_binds_exact_remote_parent_and_test_provenance_without_writes(self):
        proposal = self.prepare()
        source = proposal.action.arguments["source"]
        self.assertEqual(self.remote.mutation_count, 0)
        self.assertEqual(proposal.plan.base.commit_sha, self.remote.base_sha)
        self.assertEqual(proposal.plan.path, "example.py")
        self.assertEqual(proposal.plan.replacement, testing_fixture.AFTER)
        self.assertEqual(source["test_evidence_digest"], self.tests.read_result(self.test.run_id).evidence_digest)
        self.assertEqual(source["snapshot_digest"], self.test.snapshot.digest)
        self.assertEqual(source["revision"], self.test.snapshot.revision)
        self.assertEqual(self.effect(proposal).status, EffectStatus.INTENT_RECORDED)
        self.assertEqual(proposal.action.arguments["plan_digest"], proposal.plan.digest)
        artifact = self.reviews.load(proposal.run_id, expected_digest=proposal.review_digest)
        self.assertEqual(artifact.payload["plan"]["replacement"], testing_fixture.AFTER)
        encoded = canonical_json([event.payload for stream in (
            self.service.stream_id(proposal.run_id), proposal.action.stream_id,
        ) for event in self.store.verify_stream(stream)])
        self.assertNotIn("PRIVATE_PR_TEXT_SENTINEL", encoded)
        self.assertNotIn("return a + b", encoded)
        self.assertNotIn("PRIVATE_TEST_OUTPUT", encoded)

    def test_wrong_harness_and_unfinished_test_cannot_prepare(self):
        with self.assertRaises(TaskExecutionError):
            self.prepare(harness=HarnessSpec("different", "Different reviewed Harness"))
        pending = self.fixture.prepare()
        with self.assertRaises(TaskExecutionUnknown):
            self.prepare(test_run_id=pending.run_id)
        self.assertEqual(self.remote.mutation_count, 0)

    def test_failed_tests_cannot_prepare(self):
        pending = self.fixture.prepare()
        self.fixture.backend.status = "failed"
        self.tests.execute(pending, self.approve(pending))
        with self.assertRaises(TaskExecutionError):
            self.prepare(test_run_id=pending.run_id)
        self.assertEqual(self.remote.mutation_count, 0)

    def test_unknown_tests_cannot_prepare(self):
        pending = self.fixture.prepare()
        self.fixture.backend.lose_ack = True
        with self.assertRaises(TaskExecutionUnknown):
            self.tests.execute(pending, self.approve(pending))
        with self.assertRaises(TaskExecutionError):
            self.prepare(test_run_id=pending.run_id)
        self.assertEqual(self.remote.mutation_count, 0)

    def test_parent_before_bytes_must_match_original_review(self):
        changed = {**self.files, "example.py": "wrong prior revision\n"}
        remote = GitHubFixture(self.root / "wrong-before", changed)
        self.service.connector = GitHubConnector("fixture/agent-project", 4242, transport=remote)
        with self.assertRaises(TaskExecutionError):
            self.prepare()
        self.assertEqual(remote.mutation_count, 0)

    def test_every_tested_helper_must_match_remote_parent(self):
        changed = {**self.files, "tests/test_example.py": "different tests\n"}
        remote = GitHubFixture(self.root / "wrong-helper", changed)
        self.service.connector = GitHubConnector("fixture/agent-project", 4242, transport=remote)
        with self.assertRaises(TaskExecutionError):
            self.prepare()
        self.assertEqual(remote.mutation_count, 0)

    def test_connector_cannot_retarget_reviewed_bytes_to_another_tested_path(self):
        original = self.connector.build_plan

        def retarget(*args, **kwargs):
            return replace(original(*args, **kwargs), path="tests/test_example.py")

        with patch.object(self.connector, "build_plan", side_effect=retarget):
            with self.assertRaises(TaskExecutionError):
                self.prepare()
        self.assertEqual(self.remote.mutation_count, 0)

    def test_owner_and_exact_request_approval_required_before_claim(self):
        proposal = self.prepare()
        approved = self.approve(proposal)
        for receipt in (
            proposal.approval_request, replace(approved, request_id="wrong"),
            replace(approved, user_id="wrong"), replace(approved, decided_by="wrong"),
            replace(approved, action_digest="sha256:" + "a" * 64),
        ):
            with self.subTest(receipt=receipt), self.assertRaises(DispatchDenied):
                self.service.execute(proposal, receipt)
        self.assertEqual(self.remote.mutation_count, 0)
        self.assertEqual(self.effect(proposal).status, EffectStatus.INTENT_RECORDED)

    def test_denial_is_immutable_terminal_and_never_writes(self):
        proposal = self.prepare()
        denial = self.approve(proposal, False)
        self.service.record_decision(proposal, denial)
        self.service.record_decision(proposal, denial)
        with self.assertRaises(DispatchDenied):
            self.service.record_decision(proposal, self.approve(proposal))
        result = self.service.execute(proposal, denial)
        self.assertEqual(result.status, "denied")
        self.assertEqual(self.service.read_result(proposal.run_id), result)
        with self.assertRaises(TaskExecutionError):
            self.service.execute(proposal, denial)
        self.assertEqual(self.remote.mutation_count, 0)
        self.assertEqual(self.effect(proposal).status, EffectStatus.INTENT_RECORDED)

    def test_expired_approval_cannot_claim_or_write(self):
        proposal = self.prepare()
        self.service._clock = lambda: proposal.action.expires_at + timedelta(seconds=1)
        with self.assertRaises(DispatchDenied):
            self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.effect(proposal).status, EffectStatus.INTENT_RECORDED)
        self.assertEqual(self.remote.mutation_count, 0)

    def test_success_consumes_once_preserves_sources_and_has_bound_evidence(self):
        proposal = self.prepare()
        original_task = self.store.verify_stream("task:edit")
        original_test = self.store.verify_stream(self.tests.stream_id(self.test.run_id))

        def before_request(method, path, body):
            if method == "POST":
                self.assertEqual(self.effect(proposal).status, EffectStatus.DISPATCH_STARTED)

        self.remote.before_request = before_request
        result = self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(result.status, "published")
        self.assertEqual(self.remote.mutation_count, 5)
        self.assertEqual(self.effect(proposal).status, EffectStatus.SUCCEEDED)
        self.assertEqual(self.store.verify_stream("task:edit"), original_task)
        self.assertEqual(self.store.verify_stream(self.tests.stream_id(self.test.run_id)), original_test)
        self.assertEqual(len(self.store.verify_stream(self.service.steps_stream_id(proposal.run_id))), 10)
        self.assertEqual(self.remote.read_file(proposal.plan.commit_sha, "example.py"), testing_fixture.AFTER)
        self.assertEqual(self.remote.read_file(proposal.plan.commit_sha, "unrelated/keep.txt"), self.files["unrelated/keep.txt"])
        self.assertEqual(self.remote.read_file(proposal.plan.commit_sha, "tests/test_example.py"), self.files["tests/test_example.py"])
        self.assertEqual(self.service.read_result(proposal.run_id), result)
        with self.assertRaises(TaskExecutionError):
            self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.remote.mutation_count, 5)

    def test_workspace_changes_after_testing_do_not_change_approved_frozen_delivery(self):
        proposal = self.prepare()
        (self.fixture.source / "example.py").write_text("later unreviewed change\n")
        result = self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(result.status, "published")
        self.assertEqual(self.remote.read_file(proposal.plan.commit_sha, "example.py"), testing_fixture.AFTER)
        self.assertEqual((self.fixture.source / "example.py").read_text(), "later unreviewed change\n")

    def test_existing_unique_branch_is_rejected_without_adoption_or_write(self):
        proposal = self.prepare()
        self.remote.refs[proposal.plan.head_branch] = self.remote.base_sha
        result = self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(result.status, "rejected")
        self.assertEqual(self.effect(proposal).status, EffectStatus.FAILED)
        self.assertEqual(self.remote.mutation_count, 0)
        self.assertEqual(self.remote.refs[proposal.plan.head_branch], self.remote.base_sha)

    def test_base_drift_after_review_is_rejected_before_first_write(self):
        proposal = self.prepare()
        self.remote.refs["main"] = "0" * 40
        result = self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(result.status, "rejected")
        self.assertEqual(self.effect(proposal).status, EffectStatus.FAILED)
        self.assertEqual(self.remote.mutation_count, 0)

    def test_pending_restore_uses_new_store_connection_without_provider_calls(self):
        proposal = self.prepare()
        self.service.record_decision(proposal, self.approve(proposal))
        count = len(self.remote.calls)
        with SQLiteEventStore(self.store.database) as store:
            tasks = TaskOrchestrator(store)
            tests = TestExecutionService(
                tasks, self.fixture.snapshots, self.fixture.evidence, self.fixture.backend,
                workspace=self.fixture.workspace, review_store=self.fixture.reviews,
            )
            service = GitHubDeliveryService(tests, self.reviews, self.results, self.connector)
            restored = service.restore(proposal.run_id)
            self.assertEqual(restored.action, proposal.action)
            self.assertEqual(restored.plan, proposal.plan)
            self.assertEqual(service.decision(proposal.run_id), self.approve(proposal))
        self.assertEqual(len(self.remote.calls), count)
        self.assertEqual(self.remote.mutation_count, 0)

    def test_changed_private_review_cannot_dispatch(self):
        proposal = self.prepare()
        path = self.reviews.root / (proposal.run_id + ".json")
        path.write_text(path.read_text().replace("PRIVATE_PR_TEXT_SENTINEL", "changed review text"))
        with self.assertRaises(DeliveryArtifactError):
            self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.remote.mutation_count, 0)

    def test_changed_test_snapshot_cannot_dispatch(self):
        proposal = self.prepare()
        path = self.test.snapshot.root / "tests/test_example.py"
        path.chmod(0o644)
        path.write_text("changed after passing tests")
        path.chmod(0o444)
        with self.assertRaises(SnapshotError):
            self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.remote.mutation_count, 0)
        self.assertEqual(self.effect(proposal).status, EffectStatus.INTENT_RECORDED)

    def test_changed_connector_before_claim_has_zero_writes(self):
        proposal = self.prepare()
        self.service.connector = GitHubConnector("fixture/agent-project", 999, transport=self.remote)
        with self.assertRaises(DispatchDenied):
            self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.remote.mutation_count, 0)

    def test_changed_connector_after_claim_has_zero_writes_and_cannot_replay(self):
        proposal = self.prepare()
        original = self.store.append_batch

        def change_policy(events, **kwargs):
            result = original(events, **kwargs)
            if any(event.event_type == "github.claimed" for event in events):
                self.service.connector = GitHubConnector("fixture/agent-project", 999, transport=self.remote)
            return result

        with patch.object(self.store, "append_batch", side_effect=change_policy):
            with self.assertRaises(TaskExecutionUnknown):
                self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.remote.mutation_count, 0)
        self.assertEqual(self.service.read_result(proposal.run_id).status, "unknown")
        with self.assertRaises(TaskExecutionError):
            self.service.restore(proposal.run_id)

    def test_changed_policy_during_final_snapshot_validation_cannot_write(self):
        proposal = self.prepare()
        original = self.fixture.snapshots.validate
        count = 0

        def validate(snapshot):
            nonlocal count
            result = original(snapshot)
            count += 1
            if count == 2:
                self.service.connector = GitHubConnector("fixture/agent-project", 999, transport=self.remote)
            return result

        with patch.object(self.fixture.snapshots, "validate", side_effect=validate):
            with self.assertRaises(TaskExecutionUnknown):
                self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.remote.mutation_count, 0)

    def test_lost_ack_at_each_mutation_is_nonreplayable_unknown(self):
        for stage in ("blob", "tree", "commit", "branch", "pull_request"):
            with self.subTest(stage=stage):
                proposal = self.prepare()
                self.remote.lose_ack_at = stage
                count = self.remote.mutation_count
                with self.assertRaises(TaskExecutionUnknown):
                    self.service.execute(proposal, self.approve(proposal))
                after = self.remote.mutation_count
                self.assertGreater(after, count)
                self.assertEqual(self.service.read_result(proposal.run_id).status, "unknown")
                self.assertEqual(self.effect(proposal).status, EffectStatus.UNKNOWN)
                with self.assertRaises(TaskExecutionError):
                    self.service.execute(proposal, self.approve(proposal))
                with self.assertRaises(TaskExecutionError):
                    self.service.restore(proposal.run_id)
                self.assertEqual(self.remote.mutation_count, after)
                self.remote.lose_ack_at = None

    def test_remote_success_then_local_evidence_failure_stays_unknown(self):
        proposal = self.prepare()
        with patch.object(self.results, "save", side_effect=OSError("private disk failure")):
            with self.assertRaises(TaskExecutionUnknown):
                self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.remote.mutation_count, 5)
        self.assertEqual(self.effect(proposal).status, EffectStatus.UNKNOWN)
        self.assertEqual(self.service.read_result(proposal.run_id).status, "unknown")
        effect_before = self.store.verify_stream(proposal.action.stream_id)
        task_before = self.store.verify_stream(self.service.stream_id(proposal.run_id))
        observation = self.service.observe(proposal.run_id)
        self.assertEqual(observation.status, "matched")
        self.assertEqual(self.remote.mutation_count, 5)
        self.assertEqual(self.store.verify_stream(proposal.action.stream_id), effect_before)
        self.assertEqual(self.store.verify_stream(self.service.stream_id(proposal.run_id)), task_before)
        self.assertEqual(self.service.read_result(proposal.run_id).status, "unknown")

    def test_terminal_append_failure_preserves_successful_effect_but_unknown_workflow(self):
        proposal = self.prepare()
        original = self.store.append_batch

        def fail_terminal(events, **kwargs):
            if any(event.event_type == "github.completed" for event in events):
                raise OSError("terminal write unavailable")
            return original(events, **kwargs)

        with patch.object(self.store, "append_batch", side_effect=fail_terminal):
            with self.assertRaises(TaskExecutionUnknown):
                self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.effect(proposal).status, EffectStatus.SUCCEEDED)
        result = self.service.read_result(proposal.run_id)
        self.assertEqual(result.status, "unknown")
        self.assertEqual(result.publication["status"], "published")
        self.assertEqual(self.service.observe(proposal.run_id).status, "matched")
        self.assertEqual(self.remote.mutation_count, 5)

    def test_progress_persistence_failure_stops_before_next_remote_mutation(self):
        proposal = self.prepare()
        original = self.store.append_batch

        def fail_progress(events, **kwargs):
            if any(event.event_type == "github.step" and event.payload["phase"] == "after"
                   for event in events):
                raise OSError("progress write unavailable")
            return original(events, **kwargs)

        with patch.object(self.store, "append_batch", side_effect=fail_progress):
            with self.assertRaises(TaskExecutionUnknown):
                self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.remote.mutation_count, 1)
        self.assertEqual(self.effect(proposal).status, EffectStatus.UNKNOWN)

    def test_approval_expiring_mid_sequence_stops_further_remote_writes(self):
        proposal = self.prepare()
        original = self.service._progress

        def expire_after_first(value, claim_head, data):
            result = original(value, claim_head, data)
            if data["stage"] == "blob" and data["phase"] == "after":
                self.service._clock = lambda: proposal.action.expires_at + timedelta(seconds=1)
            return result

        with patch.object(self.service, "_progress", side_effect=expire_after_first):
            with self.assertRaises(TaskExecutionUnknown):
                self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.remote.mutation_count, 1)
        self.assertEqual(self.effect(proposal).status, EffectStatus.UNKNOWN)
        self.assertEqual(self.service.read_result(proposal.run_id).status, "unknown")

    def test_approval_expiring_while_before_marker_commits_sends_no_request(self):
        proposal = self.prepare()
        original = self.store.append_batch

        def expire_at_marker(events, **kwargs):
            result = original(events, **kwargs)
            if any(event.event_type == "github.step" and event.payload["phase"] == "before"
                   for event in events):
                self.service._clock = lambda: proposal.action.expires_at + timedelta(seconds=1)
            return result

        with patch.object(self.store, "append_batch", side_effect=expire_at_marker):
            with self.assertRaises(TaskExecutionUnknown):
                self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.remote.mutation_count, 0)
        self.assertEqual(self.effect(proposal).status, EffectStatus.UNKNOWN)
        self.assertEqual(self.service.read_result(proposal.run_id).status, "unknown")

    def test_success_requires_progress_to_name_the_same_pull_request(self):
        proposal = self.prepare()
        original = self.service._progress

        def wrong_number(value, claim_head, data):
            changed = dict(data)
            if changed["stage"] == "pull_request" and changed["phase"] == "after":
                changed["pr_number"] += 1
            return original(value, claim_head, changed)

        with patch.object(self.service, "_progress", side_effect=wrong_number):
            with self.assertRaises(TaskExecutionUnknown):
                self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.remote.mutation_count, 5)
        self.assertEqual(self.effect(proposal).status, EffectStatus.UNKNOWN)
        self.assertEqual(self.service.read_result(proposal.run_id).status, "unknown")

    def test_historical_success_rejects_an_extra_progress_record(self):
        proposal = self.prepare()
        self.service.execute(proposal, self.approve(proposal))
        stream = self.service.steps_stream_id(proposal.run_id)
        final = self.store.verify_stream(stream)[-1]
        self.store.append(stream_id=stream, event_type="github.step", actor_id=self.tasks.actor_id,
                          payload=dict(final.payload), expected_previous_hash=final.event_hash)
        with self.assertRaises(TaskExecutionError):
            self.service.read_result(proposal.run_id)

    def test_lost_pr_ack_observation_matches_without_changing_original_unknown(self):
        proposal = self.prepare()
        self.remote.lose_ack_at = "pull_request"
        with self.assertRaises(TaskExecutionUnknown):
            self.service.execute(proposal, self.approve(proposal))
        self.remote.lose_ack_at = None
        observation = self.service.observe(proposal.run_id)
        self.assertEqual(observation.status, "matched")
        self.assertEqual(observation.commit_sha, proposal.plan.commit_sha)
        self.assertEqual(self.service.read_result(proposal.run_id).status, "unknown")
        self.assertEqual(self.remote.mutation_count, 5)

    def test_absent_observation_does_not_make_unknown_replayable(self):
        proposal = self.prepare()
        self.remote.lose_ack_at = "blob"
        with self.assertRaises(TaskExecutionUnknown):
            self.service.execute(proposal, self.approve(proposal))
        self.remote.lose_ack_at = None
        observation = self.service.observe(proposal.run_id)
        self.assertEqual(observation.status, "absent")
        with self.assertRaises(TaskExecutionError):
            self.service.execute(proposal, self.approve(proposal))
        self.assertEqual(self.remote.mutation_count, 1)

    def test_unclaimed_review_cannot_be_observed_as_an_attempt(self):
        proposal = self.prepare()
        calls = len(self.remote.calls)
        with self.assertRaises(TaskExecutionError):
            self.service.observe(proposal.run_id)
        self.assertEqual(len(self.remote.calls), calls)

    def test_historical_read_does_not_need_current_connector_or_docker(self):
        proposal = self.prepare()
        expected = self.service.execute(proposal, self.approve(proposal))
        self.service.connector = object()
        self.tests.backend = object()
        self.service._clock = lambda: self.fail("historical read depends on a live clock")
        self.remote.before_request = lambda *args: self.fail("offline result read made an HTTP call")
        self.assertEqual(self.service.read_result(proposal.run_id), expected)
        with self.assertRaises(TypeError):
            expected.publication["status"] = "unknown"
        detached = expected.to_dict()
        detached["publication"]["status"] = "unknown"
        self.assertEqual(self.service.read_result(proposal.run_id).publication["status"], "published")

    def test_tampered_result_artifact_cannot_be_reported_as_success(self):
        proposal = self.prepare()
        self.service.execute(proposal, self.approve(proposal))
        path = self.results.root / (proposal.run_id + ".json")
        data = json.loads(path.read_text())
        data["payload"]["plan_digest"] = "a" * 64
        path.write_text(json.dumps(data))
        with self.assertRaises(DeliveryArtifactError):
            self.service.read_result(proposal.run_id)

    def test_competing_hosts_publish_at_most_once(self):
        proposal = self.prepare()
        approval = self.approve(proposal)
        barrier = threading.Barrier(2)

        def attempt():
            with SQLiteEventStore(self.store.database) as store:
                tasks = TaskOrchestrator(store)
                tests = TestExecutionService(
                    tasks, self.fixture.snapshots, self.fixture.evidence, self.fixture.backend,
                    workspace=self.fixture.workspace, review_store=self.fixture.reviews,
                )
                service = GitHubDeliveryService(tests, self.reviews, self.results, self.connector)
                original = service._pending

                def pending(value):
                    result = original(value)
                    barrier.wait(timeout=10)
                    return result

                service._pending = pending
                try:
                    return service.execute(proposal, approval).status
                except (ConcurrentAppendError, TaskExecutionError):
                    return "blocked"

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(lambda _: attempt(), range(2)))
        self.assertCountEqual(outcomes, ["published", "blocked"])
        self.assertEqual(self.remote.mutation_count, 5)
        dispatches = [event for event in self.store.verify_stream(proposal.action.stream_id)
                      if event.event_type == "effect.dispatch_started"]
        self.assertEqual(len(dispatches), 1)

    def test_private_stores_cannot_alias_or_live_inside_workspace(self):
        with self.assertRaises(ValueError):
            GitHubDeliveryService(self.tests, self.reviews, self.reviews, self.connector)
        unsafe = DeliveryArtifactStore(self.fixture.source / "private")
        with self.assertRaises(ValueError):
            GitHubDeliveryService(self.tests, unsafe, self.results, self.connector)


if __name__ == "__main__":
    unittest.main()
