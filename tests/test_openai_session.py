"""Fake HTTP and in-memory MCP peer. Only temporary private files."""

from argparse import Namespace
import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from aetheros.evaluation.agent_cases import DEMOS
from aetheros.integrations.hermes.completion import AdmissionError
from aetheros.ledger import SQLiteEventStore
from aetheros.tasks.openai_session import Session
from aetheros.tasks.proposal_store import CandidateStore
from scripts import aetheros_openai_agent as app
from scripts.ci.openai_demo_review import _eligible
from test_openai_agent_turn import peer
from test_proposal_run import LocalRuntime


class OpenAISessionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.args = Namespace(
            key_file=self.root / "openai.local.toml", state=self.root / "trial",
            allow_paid_agent=True, max_requests=4, max_estimated_micro_usd=13120,
            case="refund_east", authorized_commit="a" * 40, image_id="sha256:" + "b" * 64,
        )
        self.args.key_file.write_text('api_key = "mock-agent-test-only"')
        self.args.key_file.chmod(0o600)
        self.enterContext(patch.object(app.os, "environ", {}))
        self.enterContext(patch.object(
            app.subprocess, "check_output",
            side_effect=lambda cmd, **kw: "a" * 40 if "rev-parse" in cmd else b"",
        ))
        self.enterContext(patch("scripts.ci.retrieval_transport.connect", peer))
        self.enterContext(patch.object(app, "DockerProposalRuntime", return_value=LocalRuntime()))
        self.send = self.enterContext(patch.object(app.transport, "_one_post"))

    def test_explicit_authorization_and_private_files_before_key_access(self):
        with patch.object(app.transport, "_read_key") as read:
            for changes in (
                {"allow_paid_agent": False}, {"authorized_commit": None},
                {"max_requests": 5}, {"max_estimated_micro_usd": 13119},
                {"case": "other"}, {"state": app.ROOT / "bad"}, {"state": self.root},
                {"key_file": self.root / "deepseek.local.toml"},
            ):
                args = Namespace(**{**vars(self.args), **changes})
                self.assertEqual(app.live(args)["status"], "blocked")
            with patch.dict(app.os.environ, CI="true"):
                self.assertEqual(app.live(self.args)["status"], "blocked")
            with patch.object(app.subprocess, "check_output", side_effect=["a" * 40, b" M dirty"]):
                self.assertEqual(app.live(self.args)["status"], "blocked")
            read.assert_not_called()
        self.args.key_file.chmod(0o644)
        self.assertEqual(app.live(self.args)["reason"], "local_key_unavailable")
        self.assertFalse(self.args.state.exists())
        self.send.assert_not_awaited()

    def test_opt_in_route_saves_private_candidate_but_never_grants_offline_approval(self):
        case = DEMOS[self.args.case]

        async def respond(body, *, key, service):
            self.assertEqual((key, service), ("mock-agent-test-only", "openai"))
            self.assertNotIn(key.encode(), body)
            return await app.fixture(case).complete(body)

        self.send.side_effect = respond
        report = app.live(self.args)
        self.assertEqual(report["status"], "accepted")
        self.assertTrue(report["review_required"])
        self.assertEqual(report["estimated_micro_usd"], 3 * 83)
        self.assertEqual(report["usage"]["total_tokens"], 450)
        self.assertEqual((report["edit_dispatches"], report["test_dispatches"]), (0, 0))
        self.assertEqual(self.args.state.stat().st_mode & 0o777, 0o700)
        review = self.args.state / "unreviewed.patch"
        self.assertEqual(review.stat().st_mode & 0o777, 0o600)
        self.assertEqual(review.read_text(), app.patch_text(case.before, case.reference))
        self.assertEqual(app.live(self.args)["status"], "blocked")
        self.assertEqual(self.send.await_count, 3)
        with SQLiteEventStore(self.args.state / "ledger.sqlite") as store:
            session = Session(case.slug, store)
            candidate = CandidateStore(self.args.state / "candidates").recover(
                store, session.context(), user_id=session.owner, harness=session.harness,
            )
            self.assertEqual(candidate.replacement, case.reference)
            with self.assertRaisesRegex(RuntimeError, "offline settlement"):
                _eligible(store, session.context(), case, session.harness, candidate)
        for file in self.args.state.rglob("*"):
            if file.is_file():
                self.assertNotIn(b"mock-agent-test-only", file.read_bytes())
        self.assertNotIn("mock-agent-test-only", str(report))
        self.assertNotIn(case.reference, str(report))

    def test_failed_request_cannot_be_retried_and_diagnostics_remain_private(self):
        self.send.side_effect = RuntimeError("private-diagnostic")
        report = app.live(self.args)
        self.assertEqual(report["reason"], "provider_failure")
        self.assertFalse(report["review_required"])
        self.assertFalse((self.args.state / "unreviewed.patch").exists())
        self.assertNotIn("private-diagnostic", str(report))
        self.assertEqual(app.live(self.args)["status"], "blocked")
        self.send.assert_awaited_once()

    def test_reopened_session_cannot_reuse_a_consumed_task(self):
        demo = app.fixture(DEMOS["refund_missing"])
        runtime = LocalRuntime()
        candidates = CandidateStore(self.root / "candidates")
        for attempt in range(2):
            with SQLiteEventStore(self.root / "ledger.sqlite") as store:
                session = Session("refund_missing", store)
                if not attempt:
                    result = asyncio.run(session.propose(runtime, demo, candidates))
                    self.assertIsNone(result.candidate)
                    self.assertEqual(result.report["reason"], "missing_evidence")
                else:
                    with self.assertRaisesRegex(AdmissionError, "existing_attempt"):
                        asyncio.run(session.propose(runtime, demo, candidates))
        self.assertEqual(runtime.calls, 1)
        self.send.assert_not_awaited()
