"""Durable proposal attempts with real SQLite, an in-memory runtime and a fixture peer."""

import asyncio
from dataclasses import replace
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from aetheros.effects.gateway import content_digest
from aetheros.harness import HarnessSpec
from aetheros.integrations.hermes.completion import AdmissionError, ProposalBudget, Provider
from aetheros.ledger import ConcurrentAppendError, GENESIS_HASH, SQLiteEventStore
from aetheros.ledger.models import canonical_json
from aetheros.tasks import TaskOrchestrator, TaskState
from aetheros.tasks.proposal_run import proposal_stream_id, propose
from scripts.aetheros_model_probe import AFTER, context_for, fixture


class LocalRuntime:
    image_id = "sha256:" + "a" * 64

    def __init__(self):
        self.calls = 0
        self.confirm_cleanup = True

    async def run(self, request, broker, evidence):
        self.calls += 1
        try:
            await broker.exchange({
                "type": "completion_request", "model": request["model"],
                "prompt_sha256": hashlib.sha256(request["goal"].encode()).hexdigest(),
            })
            evidence["requests"] = 1
        finally:
            evidence.update(termination_confirmed=True, cleanup_confirmed=self.confirm_cleanup)


class ProposalRunTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        path = Path(directory) / "ledger.sqlite"
        self.store = self.enterContext(SQLiteEventStore(path))
        self.other = self.enterContext(SQLiteEventStore(path))
        self.runtime = LocalRuntime()
        self.harness = HarnessSpec("proposal", "PRIVATE_SYSTEM", model_route="offline-fixture-v1")
        self.tasks = TaskOrchestrator(self.store)
        task = self.tasks.create_task(
            user_id="PRIVATE_OWNER", goal="Fix addition", harness=self.harness, task_id="PRIVATE_TASK",
        )
        self.ctx = context_for(task.task_id)
        self.stream = proposal_stream_id(task.task_id)

    async def submit(self, *, store=None, provider=None, harness=None, budget=None):
        return await propose(
            store or self.store, self.ctx, harness=harness or self.harness, runtime=self.runtime,
            provider=provider or fixture("valid"), budget=budget or ProposalBudget(),
        )

    def settled(self):
        reserved, terminal = self.other.verify_stream(self.stream)
        self.assertEqual(reserved.event_type, "model.proposal_reserved")
        self.assertEqual(terminal.event_type, "model.proposal_settled")
        self.assertEqual(terminal.previous_hash, reserved.event_hash)
        for key in ("execution_id", "context_digest", "harness_digest", "request_sha256", "budget"):
            self.assertEqual(terminal.payload[key], reserved.payload[key])
        self.assertEqual(terminal.payload["live_attempts"], 0)
        self.assertEqual(self.tasks.get_task(self.ctx.task_id).state, TaskState.CREATED)
        return terminal.payload

    async def test_accepted_candidate_and_private_inputs_stay_out_of_the_ledger(self):
        result = await self.submit()
        report = self.settled()
        self.assertEqual(canonical_json(report), canonical_json(result.report))
        self.assertEqual(report["status"], "accepted")
        self.assertEqual(report["candidate_digest"], content_digest(result.candidate.to_dict()))
        self.assertEqual(report["context_digest"], self.ctx.digest)
        self.assertEqual(result.candidate.replacement, AFTER)
        serialized = canonical_json([e.payload for e in self.store.verify_stream(self.stream)])
        for text in ("PRIVATE_", self.ctx.issue.body, "return a - b", "return a + b", "Use addition."):
            self.assertNotIn(text, serialized)
            self.assertNotIn(text, repr(result))
        self.assertNotIn(self.ctx.task_id, self.stream)
        with self.assertRaises(ConcurrentAppendError):
            await self.submit(store=self.other)
        self.assertEqual(self.runtime.calls, 1)

    async def test_bad_path_consumes_the_only_attempt_without_an_edit(self):
        result = await self.submit(provider=fixture("wrong_path"))
        report = self.settled()
        self.assertEqual((report["status"], report["reason"]), ("rejected", "path_mismatch"))
        self.assertIsNone(result.candidate)
        self.assertIsNone(report["candidate_digest"])
        self.assertEqual(report["provider_attempts"], 1)
        with self.assertRaises(ConcurrentAppendError):
            await self.submit(store=self.other)
        self.assertEqual(self.runtime.calls, 1)

    async def test_second_connection_cannot_replay_during_or_after_cancellation(self):
        started = asyncio.Event()

        async def pending(_body):
            started.set()
            await asyncio.Future()

        original = asyncio.create_task(self.submit(provider=Provider(pending)))
        await asyncio.wait_for(started.wait(), timeout=2)
        reservation, = self.other.verify_stream(self.stream)
        self.assertEqual(reservation.event_type, "model.proposal_reserved")
        with self.assertRaises(ConcurrentAppendError):
            await self.submit(store=self.other)
        original.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await original
        report = self.settled()
        self.assertEqual((report["status"], report["reason"]), ("unknown", "cancelled"))
        self.assertEqual(report["provider_attempts"], 1)
        self.assertIsNone(report["usage"])
        self.assertIsNone(report["candidate_digest"])
        with self.assertRaises(ConcurrentAppendError):
            await self.submit(store=self.other)
        self.assertEqual(self.runtime.calls, 1)

    async def test_terminal_compare_and_swap_does_not_overwrite_a_newer_head(self):
        async def interleave(body):
            self.other.append(
                stream_id=self.stream, event_type="fixture.concurrent_change", actor_id="peer", payload={},
            )
            return await fixture("valid").complete(body)

        with self.assertRaises(ConcurrentAppendError):
            await self.submit(provider=Provider(interleave))
        events = self.store.verify_stream(self.stream)
        self.assertEqual([e.event_type for e in events],
                         ["model.proposal_reserved", "fixture.concurrent_change"])
        with self.assertRaises(ConcurrentAppendError):
            await self.submit()
        self.assertEqual(self.runtime.calls, 1)

    async def test_issue_association_race_prevents_reservation_and_runtime_start(self):
        issue_stream = "github-issue:" + self.ctx.task_id
        append = self.store.append_batch

        def interleave(events, *, expected_heads):
            self.assertEqual(expected_heads[issue_stream], GENESIS_HASH)
            self.other.append(
                stream_id=issue_stream, event_type="fixture.changed", actor_id="peer", payload={},
            )
            return append(events, expected_heads=expected_heads)

        with patch.object(self.store, "append_batch", side_effect=interleave), \
                self.assertRaises(ConcurrentAppendError):
            await self.submit()
        with self.assertRaisesRegex(AdmissionError, "issue_mismatch"):
            await self.submit()
        self.assertFalse(self.store.verify_stream(self.stream))
        self.assertEqual(self.runtime.calls, 0)

    async def test_route_task_and_budget_rejections_precede_reservation(self):
        for kwargs, reason in (
            ({"harness": replace(self.harness, model_route="other")}, "route_mismatch"),
            ({"harness": replace(self.harness, system_prompt="other")}, "task_mismatch"),
            ({"budget": ProposalBudget(request_bytes=1)}, "input_budget"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(AdmissionError, reason):
                await self.submit(**kwargs)
        self.assertFalse(self.store.verify_stream(self.stream))
        self.assertEqual(self.runtime.calls, 0)

    async def test_unconfirmed_cleanup_with_valid_output_cannot_release_a_candidate(self):
        self.runtime.confirm_cleanup = False
        result = await self.submit()
        report = self.settled()
        self.assertEqual((report["status"], report["reason"]), ("unknown", "unconfirmed_turn"))
        self.assertIsNone(result.candidate)
        self.assertIsNone(report["candidate_digest"])

    async def test_provider_failure_does_not_persist_exception_text(self):
        async def fail(_body):
            raise RuntimeError("PRIVATE_TRANSPORT_DETAIL")

        result = await self.submit(provider=Provider(fail))
        report = self.settled()
        self.assertEqual((report["status"], report["reason"]), ("unknown", "provider_failure"))
        self.assertNotIn("PRIVATE", canonical_json(report))
        self.assertIsNone(result.candidate)
