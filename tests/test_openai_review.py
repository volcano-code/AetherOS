"""Review a scripted provider with real temporary ledgers and in-memory tool peers."""

import asyncio
from argparse import Namespace
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from aetheros.evaluation.agent_cases import DEMOS, RULE
from aetheros.evaluation.oracle import _assess
from aetheros.ledger import ConcurrentAppendError, SQLiteEventStore
from aetheros.tasks.openai_agent import OpenAIAgentTurn
from aetheros.tasks.openai_review import claim, recover, review_stream
from aetheros.tasks.openai_session import Session
from aetheros.tasks.proposal_store import CandidateStore
from scripts import aetheros_openai_agent as app
from scripts import aetheros_openai_review as cli
from test_openai_agent_turn import peer
from test_proposal_run import LocalRuntime


BACKEND = "b" * 64


class OpenAIReviewTests(unittest.TestCase):
    def prepare(self, *, live=True, change=None):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.case = DEMOS["refund_east"]
        runtime = LocalRuntime()
        # Only the reported mode changes. The callback always uses a local script.
        provider = replace(app.fixture(self.case), live=live)
        metrics = OpenAIAgentTurn.metrics

        def reported(turn):
            data = metrics(turn)
            if change:
                # Produce a valid event chain containing inconsistent metrics.
                change(data)
            return data

        ledger = self.root / "ledger.sqlite"
        with (
            SQLiteEventStore(ledger) as store,
            patch("scripts.ci.retrieval_transport.connect", peer),
            patch.object(OpenAIAgentTurn, "metrics", reported),
        ):
            result = asyncio.run(Session(self.case.slug, store).propose(
                runtime, provider, CandidateStore(self.root / "candidates"),
            ))
        self.assertEqual(result.report["status"], "accepted")
        self.digest = result.report["candidate_digest"]
        self.patch = self.root / "unreviewed.patch"
        self.patch.write_bytes(app.patch_text(self.case.before, result.candidate.replacement).encode())
        self.store = self.enterContext(SQLiteEventStore(ledger))
        self.session = Session(self.case.slug, self.store)
        self.stream = review_stream(self.session.context().task_id)

    def test_inspect_and_deny_are_offline_and_start_no_worker(self):
        self.prepare()
        args = Namespace(command="inspect", case=self.case.slug, state=self.root,
                         candidate_digest=self.digest)
        with patch.object(cli, "review_approved") as worker:
            self.assertEqual(cli.run(args)["status"], "pending_review")
            flag = self.root / "CANCEL"
            flag.touch()
            self.assertEqual(cli.run(args)["status"], "cancelled")
            flag.unlink()
            args.command = "deny"
            self.assertEqual(cli.run(args)["status"], "denied")
            args.command = "inspect"
            self.assertEqual(cli.run(args)["edit_dispatches"], 0)
            worker.assert_not_called()

    def test_unsettled_approval_is_not_reported_as_success_or_reusable(self):
        self.prepare()
        _, approval = claim(self.session, self.root, self.digest, approve=True, backend_digest=BACKEND)
        result = cli.inspect(self.session, self.root)
        self.assertEqual(result["status"], "incomplete")
        self.assertFalse(result["replay_allowed"])
        self.store.append(stream_id=self.stream, actor_id=self.session.owner,
                          event_type="openai.review_started", payload={"candidate_digest": "0" * 64},
                          expected_previous_hash=approval.event_hash)
        with self.assertRaises(ValueError):
            cli.inspect(self.session, self.root)

    def test_settlement_cannot_override_verified_metrics_or_inflate_scores(self):
        self.prepare()
        candidate, _, _ = recover(self.session, self.root)
        result = dict(backend_digest=BACKEND, source_sha256=sha256(candidate.replacement.encode()).hexdigest(),
                      cleanup_confirmed=True, status="passed", approval="operator_digest",
                      development_cases=4, edit_dispatches=1, test_dispatches=1, independent_runs=1,
                      snapshot_digest="a" * 64)
        for suite in ("development", "independent"):
            expected = _assess(self.case, suite, None)
            result[suite] = dict(matched=expected.total, total=expected.total, status="passed",
                                 suite_sha256=expected.suite_sha256)
        self.assertEqual(cli._verified_result(result, self.case, candidate, BACKEND), result)
        for location, key, bad in (("", "source_sha256", "x"), ("", "backend_digest", "y"),
                                   ("", "usage", {}), ("", "cleanup_confirmed", False),
                                   ("independent", "matched", 5), ("development", "total", 3),
                                   ("development", "suite_sha256", "x")):
            changed = deepcopy(result)
            (changed[location] if location else changed)[key] = bad
            with self.assertRaises(ValueError):
                cli._verified_result(changed, self.case, candidate, BACKEND)

    def test_recover_after_restart_verifies_candidate_cost_and_both_mcp_receipts(self):
        self.prepare()
        candidate, summary, guards = recover(self.session, self.root)
        self.assertEqual(candidate.replacement, self.case.reference)
        self.assertEqual(summary["patch_sha256"], sha256(self.patch.read_bytes()).hexdigest())
        self.assertEqual(summary["candidate_digest"], self.digest)
        self.assertEqual(summary["actions"], ["search", "read", "propose"])
        self.assertEqual(summary["policy"], RULE)
        self.assertEqual(summary["mcp_receipts"], 2)
        self.assertEqual(summary["usage"]["total_tokens"], 450)
        self.assertEqual(summary["estimated_micro_usd"], 249)
        self.assertIsNone(summary["billed_cost"])
        self.assertEqual(len(guards), 3)
        self.assertFalse(self.store.verify_stream(self.stream))

    def test_approval_is_single_use_and_pins_the_backend(self):
        self.prepare()
        candidate, event = claim(self.session, self.root, self.digest,
                                 approve=True, backend_digest=BACKEND)
        self.assertEqual(candidate.replacement, self.case.reference)
        self.assertEqual(event.event_type, "openai.review_approved")
        self.assertEqual(event.payload["backend_digest"], BACKEND)
        with self.assertRaises(ConcurrentAppendError):
            claim(self.session, self.root, self.digest, approve=True, backend_digest=BACKEND)
        self.assertEqual(len(self.store.verify_stream(self.stream)), 1)

    def test_denial_prevents_later_approval(self):
        self.prepare()
        _, event = claim(self.session, self.root, self.digest, approve=False)
        self.assertEqual(event.event_type, "openai.review_denied")
        with self.assertRaises(ConcurrentAppendError):
            claim(self.session, self.root, self.digest, approve=True, backend_digest=BACKEND)
        self.assertEqual(len(self.store.verify_stream(self.stream)), 1)

    def test_wrong_digest_missing_backend_and_cancel_block_before_claim(self):
        self.prepare()
        for digest, decision, backend in (
            ("0" * 64, True, BACKEND), (self.digest, True, None),
            (self.digest, True, "B" * 64), (self.digest, True, "z" * 64),
            (self.digest, True, "b" * 63), (self.digest, True, True),
            (self.digest, False, ""), (self.digest, False, 0),
            (self.digest, False, BACKEND), (self.digest, 1, BACKEND),
        ):
            with self.subTest(decision=decision, backend=backend), self.assertRaises(ValueError):
                claim(self.session, self.root, digest, approve=decision, backend_digest=backend)
        (self.root / "CANCEL").touch()
        with self.assertRaises(ValueError):
            claim(self.session, self.root, self.digest, approve=True, backend_digest=BACKEND)
        self.assertFalse(self.store.verify_stream(self.stream))

    def test_modified_or_symlinked_patch_fails_closed(self):
        self.prepare()
        original = self.patch.read_bytes()
        self.patch.write_bytes(b"!" + original[1:])
        with self.assertRaises(ValueError):
            recover(self.session, self.root)
        other = self.root / "other.patch"
        other.write_bytes(original)
        self.patch.unlink()
        self.patch.symlink_to(other)
        with self.assertRaises(ValueError):
            recover(self.session, self.root)
        self.assertFalse(self.store.verify_stream(self.stream))

    def test_offline_settlement_cannot_be_reviewed_as_live(self):
        self.prepare(live=False)
        with self.assertRaises(ValueError):
            recover(self.session, self.root)

    def test_cost_aggregation_and_per_request_usage_are_rechecked(self):
        for name, change in (
            ("amount", lambda m: m.update(estimated_micro_usd=248)),
            ("per-step", lambda m: m["agent_steps"][0].update(estimated_micro_usd=82)),
            ("total", lambda m: m["usage"].update(total_tokens=1)),
            ("tokens", lambda m: m["agent_steps"][1]["usage"].update(completion_tokens=True)),
        ):
            with self.subTest(name=name):
                self.prepare(change=change)
                with self.assertRaises(ValueError):
                    recover(self.session, self.root)

    def test_mcp_revision_citation_and_receipt_must_match(self):
        for name, change in (
            ("revision", lambda m: m.update(agent_revision="0" * 64)),
            ("citation", lambda m: m["agent_steps"][1]["citation"].update(path="fake.py")),
            ("search", lambda m: m["agent_steps"][0].update(result_digest="0" * 64)),
            ("read", lambda m: m["agent_steps"][1].update(effect="0" * 64)),
        ):
            with self.subTest(name=name):
                self.prepare(change=change)
                with self.assertRaises(ValueError):
                    claim(self.session, self.root, self.digest, approve=True, backend_digest=BACKEND)
                self.assertFalse(self.store.verify_stream(self.stream))
