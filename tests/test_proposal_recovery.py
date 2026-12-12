"""Restart after a proposal without another provider call or an editable approval."""

from dataclasses import replace
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from aetheros.harness import HarnessSpec
from aetheros.integrations.hermes.completion import AdmissionError, ProposalBudget
from aetheros.ledger import ConcurrentAppendError, GENESIS_HASH, SQLiteEventStore
from aetheros.ledger.models import canonical_json
from aetheros.tasks import TaskExecutionError, TaskOrchestrator
from aetheros.tasks.github_issue import GitHubIssueService
from aetheros.tasks.model_proposal import ProposalRejected, RepairFeedback
from aetheros.tasks.proposal_run import propose, proposal_stream_id
from aetheros.tasks.proposal_store import CandidateStore, CandidateStoreError
from aetheros.tasks.repair_policy import child_stream
from scripts.aetheros_model_probe import AFTER, context_for, fixture
from test_proposal_run import LocalRuntime


class RepairContextTests(unittest.TestCase):
    def test_failed_content_and_evidence_are_bound_without_changing_the_preimage(self):
        first = context_for("one")
        previous = "def add(a, b): return a * b\n"
        repair = RepairFeedback(previous, "e" * 64)
        second = replace(first, task_id="two", repair=repair)
        value = json.loads(second.prompt())
        self.assertNotIn("repair", json.loads(first.prompt())["input"])
        self.assertEqual(value["input"]["source"], first.source)
        self.assertEqual(value["input"]["repair"], {
            "reason": "development_assertion_failed", "previous_replacement": previous,
            "evidence_digest": "e" * 64,
        })
        self.assertNotIn("a * b", repr(repair))
        self.assertNotIn("a * b", repr(second))
        reply = {**value["reply"], "replacement": AFTER, "explanation": "Fix the operation."}
        raw = canonical_json(reply)
        self.assertEqual(
            second.parse(raw).expected_sha256, hashlib.sha256(first.source.encode()).hexdigest(),
        )
        for change in (None, replace(repair, evidence_digest="b" * 64),
                       replace(repair, previous_replacement=previous + "\n")):
            with self.assertRaisesRegex(ProposalRejected, "context_mismatch"):
                replace(second, repair=change).parse(raw)

    def test_reviewed_development_codes_are_closed_and_bound_to_the_proposal(self):
        context = context_for("retry")
        feedback = RepairFeedback("return 0", "e" * 64, feedback_codes=("config_preserve_zero",))
        repair = replace(context, repair=feedback)
        prompt = json.loads(repair.prompt())
        self.assertEqual(prompt["input"]["repair"].get("feedback_codes"), ["config_preserve_zero"])
        raw = canonical_json({**prompt["reply"], "replacement": AFTER, "explanation": "Fix."})
        other = replace(feedback, feedback_codes=("config_explicit_false",))
        with self.assertRaisesRegex(ProposalRejected, "context_mismatch"):
            replace(context, repair=other).parse(raw)
        for codes in (
            ("unknown",), ("config_preserve_zero", "config_preserve_zero"),
            ("hidden_failure",), ("PRIVATE LOG",), ("",), (None,), ({},),
            "config_preserve_zero", ["config_preserve_zero"], None,
        ):
            with self.subTest(codes=codes), self.assertRaises(ValueError):
                replace(feedback, feedback_codes=codes)

    def test_repair_has_no_free_form_logs_or_unknown_failure_class(self):
        first = context_for("one")
        for replacement, evidence in (
            ("", "a" * 64), (" ", "a" * 64), ("x" * 16385, "a" * 64),
            ("ok", "SECRET LOG"), ("ok", "a" * 65), ("ok", None),
        ):
            with self.assertRaises(ValueError):
                RepairFeedback(replacement, evidence)
        with self.assertRaises(ValueError):
            replace(first, repair={"reason": "hidden_test"})
        with self.assertRaises(ValueError):
            replace(first, repair=RepairFeedback(first.source, "e" * 64))


class ProposalRecoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.root / "ledger.sqlite"
        self.store = self.enterContext(SQLiteEventStore(self.db))
        self.harness = HarnessSpec("example", "PRIVATE_SYSTEM", model_route="offline-fixture-v1")
        self.runtime = LocalRuntime()
        task = TaskOrchestrator(self.store).create_task(
            user_id="owner", goal="Fix addition", harness=self.harness,
        )
        self.ctx = context_for(task.task_id)
        self.stream = proposal_stream_id(task.task_id)
        self.private = self.root / "candidates"

    async def submit(self, **kwargs):
        return await propose(
            self.store, self.ctx, harness=self.harness, runtime=self.runtime,
            provider=fixture("valid"), budget=ProposalBudget(), **kwargs,
        )

    async def test_unmanaged_task_does_not_accept_a_standalone_repair(self):
        self.ctx = replace(self.ctx, repair=RepairFeedback("return 1", "a" * 64))
        with self.assertRaises(TaskExecutionError):
            await self.submit(candidate_store=CandidateStore(self.private))
        self.assertEqual(self.runtime.calls, 0)
        self.assertFalse(self.store.verify_stream(self.stream))

    async def test_mismatched_issue_goal_blocks_reservation(self):
        self.store.append(
            stream_id=GitHubIssueService.stream_id(self.ctx.task_id),
            event_type="github.issue_bound", actor_id="host", payload={
                "task_id": self.ctx.task_id, "user_id": "owner", "issue_digest": self.ctx.issue.digest,
                "harness_digest": self.harness.digest, "goal_digest": "b" * 64,
            },
        )
        with self.assertRaisesRegex(AdmissionError, "issue_mismatch"):
            await self.submit(candidate_store=CandidateStore(self.private))
        self.assertEqual(self.runtime.calls, 0)

    async def test_task_record_for_another_identity_cannot_consume_the_slot(self):
        self.ctx = replace(self.ctx, task_id="another")
        self.store.append(
            stream_id=TaskOrchestrator.stream_id(self.ctx.task_id), event_type="task.created",
            actor_id="owner", payload={
                "task_id": "other", "user_id": "owner", "goal": "Fix addition",
                "harness_digest": self.harness.digest,
            },
        )
        with self.assertRaisesRegex(AdmissionError, "task_mismatch"):
            await self.submit(candidate_store=CandidateStore(self.private))
        self.assertEqual(self.runtime.calls, 0)

    async def test_stale_parent_blocks_reservation_and_cannot_replace_mandatory_heads(self):
        parent = "workflow:one"
        self.store.append(stream_id=parent, event_type="cancelled", actor_id="peer", payload={})
        for expected in ({parent: GENESIS_HASH}, {self.stream: "a" * 64},
                         {TaskOrchestrator.stream_id(self.ctx.task_id): GENESIS_HASH}):
            with self.assertRaises(ConcurrentAppendError):
                await self.submit(expected_heads=expected)
        self.assertFalse(self.store.verify_stream(self.stream))
        self.assertEqual(self.runtime.calls, 0)

    async def test_child_binding_race_blocks_independent_proposal(self):
        append = self.store.append_batch

        def interleave(events, *, expected_heads):
            with SQLiteEventStore(self.db) as other:
                other.append(stream_id=child_stream(self.ctx.task_id),
                             event_type="repair.opened", actor_id="peer", payload={})
            return append(events, expected_heads=expected_heads)

        with patch.object(self.store, "append_batch", side_effect=interleave), \
                self.assertRaises(ConcurrentAppendError):
            await self.submit()
        self.assertEqual(self.runtime.calls, 0)
        self.assertFalse(self.store.verify_stream(self.stream))

    async def test_orphan_after_lost_settlement_cannot_authorize_a_candidate_or_retry(self):
        private = CandidateStore(self.private)
        with patch.object(self.store, "append", side_effect=RuntimeError("lost settlement")), \
                self.assertRaisesRegex(RuntimeError, "lost settlement"):
            await self.submit(candidate_store=private)
        self.assertEqual(len(list(self.private.iterdir())), 1)
        with self.assertRaises(CandidateStoreError):
            private.recover(self.store, self.ctx, user_id="owner", harness=self.harness)
        with self.assertRaises(ConcurrentAppendError):
            await self.submit(candidate_store=private)
        self.assertEqual(self.runtime.calls, 1)

    async def test_reopen_recovers_exact_candidate_but_no_permission_or_retry(self):
        result = await self.submit(candidate_store=CandidateStore(self.private))
        path, = self.private.iterdir()
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),
                         result.report["candidate_artifact_digest"])
        self.assertNotIn("return a + b", canonical_json(result.report))
        self.assertNotIn(self.ctx.issue.body, path.read_text())
        with SQLiteEventStore(self.db) as reopened:
            candidate = CandidateStore(self.private).recover(
                reopened, self.ctx, user_id="owner", harness=self.harness,
            )
            self.assertEqual(candidate.replacement, AFTER)
            self.assertEqual(candidate, result.candidate)
            self.assertEqual(len(reopened.verify_stream(TaskOrchestrator.stream_id(self.ctx.task_id))), 1)
        with self.assertRaises(ConcurrentAppendError):
            await self.submit(candidate_store=CandidateStore(self.private))
        self.assertEqual(self.runtime.calls, 1)

    async def test_recovery_checks_identity_source_harness_and_issue_association(self):
        private = CandidateStore(self.private)
        await self.submit(candidate_store=private)
        for change in (
            {"user_id": "peer"}, {"harness": replace(self.harness, system_prompt="changed")},
            {"context": replace(self.ctx, revision="d" * 40)},
            {"context": replace(self.ctx, task_id="another")},
            {"context": replace(self.ctx, issue=replace(self.ctx.issue, body="changed"))},
            {"context": replace(self.ctx, source="new version")},
        ):
            args = dict(context=self.ctx, user_id="owner", harness=self.harness)
            with self.assertRaises(CandidateStoreError):
                private.recover(self.store, **{**args, **change})
        self.store.append(
            stream_id=GitHubIssueService.stream_id(self.ctx.task_id),
            event_type="fixture.change", actor_id="peer", payload={},
        )
        with self.assertRaises(CandidateStoreError):
            private.recover(self.store, self.ctx, user_id="owner", harness=self.harness)

    async def test_unreadable_changed_or_missing_artifact_does_not_reopen_the_slot(self):
        private = CandidateStore(self.private)
        await self.submit(candidate_store=private)
        path, = self.private.iterdir()
        path.chmod(0o644)
        with self.assertRaises(CandidateStoreError):
            private.recover(self.store, self.ctx, user_id="owner", harness=self.harness)
        path.chmod(0o600)
        path.write_bytes(b"{}")
        with self.assertRaises(CandidateStoreError):
            private.recover(self.store, self.ctx, user_id="owner", harness=self.harness)
        path.unlink()
        with self.assertRaises(CandidateStoreError):
            private.recover(self.store, self.ctx, user_id="owner", harness=self.harness)
        with self.assertRaises(ConcurrentAppendError):
            await self.submit(candidate_store=private)
        self.assertEqual(self.runtime.calls, 1)

    async def test_failure_to_publish_before_settlement_denies_release(self):
        private = CandidateStore(self.private)
        self.private.chmod(0o755)
        result = await self.submit(candidate_store=private)
        self.assertIsNone(result.candidate)
        _, terminal = self.store.verify_stream(self.stream)
        self.assertEqual(terminal.payload["status"], "unknown")
        self.assertEqual(terminal.payload["reason"], "candidate_store_failure")
        self.assertIsNone(terminal.payload["candidate_digest"])
        self.assertIsNone(terminal.payload["candidate_artifact_digest"])
        self.private.chmod(0o700)
        with self.assertRaises(CandidateStoreError):
            private.recover(self.store, self.ctx, user_id="owner", harness=self.harness)
        with self.assertRaises(ConcurrentAppendError):
            await self.submit(candidate_store=private)
