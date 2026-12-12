"""Offline failure boundaries for the two-round repair host."""

import asyncio
from unittest.mock import patch

from aetheros.integrations.hermes.completion import ProposalBudget, Provider
from aetheros.ledger import ConcurrentAppendError
from aetheros.tasks import TaskExecutionError, TaskExecutionUnknown
from aetheros.tasks.proposal_run import propose, proposal_stream_id
from aetheros.tasks.proposal_store import CandidateStoreError
from aetheros.testing.evidence import TestEvidenceError
from test_repair_workflow import RepairFixture, consent, expiry


class RepairFailureTests(RepairFixture):
    def test_competing_intakes_commit_one_child_and_no_partial_issue_or_task(self):
        peer = self.workflow(self.connection())
        append = self.store.append_batch
        attempts = []

        def interleave(events, *, expected_heads):
            attempts.append((events[-1].payload["task_id"], peer.begin(self.tests)))
            return append(events, expected_heads=expected_heads)

        # Force the second connection to commit after the first has staged
        # its private issue snapshot, before its multi-stream CAS.
        with patch.object(self.store, "append_batch", side_effect=interleave), \
                self.assertRaises(ConcurrentAppendError):
            self.flow.begin(self.tests)
        (loser, winner), = attempts
        self.assertNotEqual(loser, winner)
        self.assertEqual(self.flow.begin(self.tests), winner)
        self.assertEqual(self.flow.issues.read(winner).issue.digest, self.client.read(13).digest)
        self.assertIsNone(self.flow.issues.tasks.get_task(loser))
        self.assertFalse(self.store.verify_stream(self.flow.issues.stream_id(loser)))
        self.assertEqual(len(self.store.verify_stream(self.flow.stream)), 1)
        self.assertEqual(self.runtime.calls, 0)

    def test_peer_cannot_replay_or_close_an_in_flight_reservation(self):
        peer = self.workflow(self.connection())
        self.flow.begin(self.tests)
        self.answer = self.case.reference

        async def interleave(body):
            with self.assertRaises(TaskExecutionUnknown):
                peer.settle(self.tests)
            with self.assertRaises(ConcurrentAppendError):
                await peer.submit(self.runtime, self.provider)
            return await self.respond(body)

        result = asyncio.run(self.flow.submit(self.runtime, Provider(interleave)))
        self.assertEqual(result.report["status"], "accepted")
        self.assertEqual(self.runtime.calls, 1)
        self.assertEqual(len(self.inputs), 1)

    def assert_stopped(self, result, outcome, reason):
        self.assertEqual((result.report["status"], result.report["reason"]), (outcome, reason))
        self.assertEqual(result.report["live_attempts"], 0)
        self.assertIsNone(result.candidate)
        with self.assertRaises((CandidateStoreError, TaskExecutionError)):
            self.flow.prepare_edit(self.editor, expires_at=expiry())
        self.assertEqual(self.flow.settle(self.tests), outcome)
        self.stage("second")
        with self.assertRaises(TaskExecutionError):
            self.flow.begin(self.tests, repair=True)
        self.assertEqual(self.runtime.calls, 1)
        self.assertFalse(self.backend.calls)
        self.assertEqual(self.fixture.mutation_count, 0)

    def test_proposal_deadline_never_enters_repair(self):
        self.flow = self.workflow(self.store, budget=ProposalBudget(wall_seconds=1))
        self.flow.begin(self.tests)

        async def pending(_body):
            await asyncio.sleep(5)  # A broken deadline must still leave the test bounded.

        result = asyncio.run(self.flow.submit(self.runtime, Provider(pending)))
        self.assert_stopped(result, "unknown", "deadline")

    def test_unconfirmed_runtime_discards_even_a_valid_candidate(self):
        self.runtime.confirm_cleanup = False
        self.answer = self.case.reference
        self.flow.begin(self.tests)
        result = asyncio.run(self.flow.submit(self.runtime, self.provider))
        self.assert_stopped(result, "unknown", "unconfirmed_turn")

    def test_unchanged_output_is_rejected_without_retry(self):
        self.answer = self.case.before
        self.flow.begin(self.tests)
        result = asyncio.run(self.flow.submit(self.runtime, self.provider))
        self.assert_stopped(result, "rejected", "empty_change")

    def test_test_timeout_is_not_an_assertion_failure(self):
        test = self.edited(self.prepare())
        self.backend.status = "timed_out"
        self.tests.execute(test, consent(test))
        self.assertEqual(self.flow.settle(self.tests), "timed_out")
        with self.assertRaises(TaskExecutionError):
            self.delivery(test)
        self.stage("second")
        with self.assertRaises(TaskExecutionError):
            self.flow.begin(self.tests, repair=True)
        self.assertEqual(len(self.backend.calls), 1)
        self.assertEqual(self.runtime.calls, 1)

    def test_same_git_tree_under_new_parent_cannot_receive_the_approved_change(self):
        test = self.edited(self.prepare(good=True))
        self.assertEqual(self.outcome(test, good=True), "passed")
        author = self.fixture._commit(self.base.commit_sha)["author"]
        self.fixture.refs["main"] = self.fixture._write_commit({
            "tree": self.fixture.base_tree, "parents": [self.base.commit_sha],
            "message": "Unrelated empty commit", "author": author, "committer": author,
        })
        current = self.connector.read_base("main", tuple(self.files))
        self.assertEqual(current.files, self.base.files)
        self.assertNotEqual(current.commit_sha, self.base.commit_sha)
        with self.assertRaises(TaskExecutionError):
            self.delivery(test)
        self.assertEqual(self.fixture.mutation_count, 0)
        self.assertEqual(self.store.verify_stream(self.flow.stream)[-1].event_type, "repair.closed")

    def test_first_test_stream_change_invalidates_previously_eligible_repair(self):
        test = self.edited(self.prepare())
        self.assertEqual(self.outcome(test), "repairable")
        self.connection().append(
            stream_id=self.tests.stream_id(test.run_id), actor_id="peer",
            event_type="fixture.changed", payload={},
        )
        self.stage("second")
        with self.assertRaises(TaskExecutionError):
            self.flow.begin(self.tests, repair=True)
        self.assertEqual(len(self.store.verify_stream(self.flow.stream)), 3)
        self.assertEqual(self.runtime.calls, 1)

    def test_raw_proposal_cannot_drop_first_round_guards_after_context_selection(self):
        first = self.edited(self.prepare())
        self.assertEqual(self.outcome(first), "repairable")
        self.stage("second")
        task_id = self.flow.begin(self.tests, repair=True)
        context = self.flow.context()
        parent = self.store.verify_stream(self.flow.stream)[-1]
        self.connection().append(
            stream_id=self.tests.stream_id(first.run_id), actor_id="peer",
            event_type="fixture.changed", payload={},
        )
        with self.assertRaises((ConcurrentAppendError, TaskExecutionError)):
            asyncio.run(propose(
                self.store, context, harness=self.harness, runtime=self.runtime,
                provider=self.provider, budget=self.flow.budget, candidate_store=self.flow.candidates,
                expected_heads={self.flow.stream: parent.event_hash},
            ))
        self.assertFalse(self.store.verify_stream(proposal_stream_id(task_id)))
        self.assertEqual(self.runtime.calls, 1)

    def test_corrupt_private_evidence_cannot_supply_repair_feedback(self):
        test = self.edited(self.prepare())
        self.assertEqual(self.outcome(test), "repairable")
        evidence = self.root / "evidence" / (test.run_id + ".json")
        self.assertTrue(evidence.is_file())
        evidence.write_bytes(b"{}")
        self.stage("second")
        with self.assertRaises((TaskExecutionError, TestEvidenceError)):
            self.flow.begin(self.tests, repair=True)
        self.assertEqual(len(self.store.verify_stream(self.flow.stream)), 3)
        self.assertEqual(self.runtime.calls, 1)
