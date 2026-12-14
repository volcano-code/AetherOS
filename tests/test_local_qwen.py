"""Exercise local routing and owner-scoped patch export without any real model call."""

import asyncio
from copy import deepcopy
from functools import partial
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from aetheros.approvals import ApprovalError
from aetheros.approvals.web import ApprovalWebApp
from aetheros.integrations.hermes import local_qwen as local
from aetheros.integrations.hermes.completion import AdmissionError, OneCompletion, ProposalBudget
from aetheros.workbench.patch import digest
from scripts import aetheros_qwen_probe as probe
from scripts.aetheros_verify_patch import restore
from test_approval_web import ORIGIN, exchange
import test_workbench_worker as support


def synthetic(request):
    user = json.loads(request["messages"][-1]["content"])
    reply = dict(user["reply"], replacement="def resolve(default, env, explicit):\n    return 1",
                 explanation="Synthetic reply")
    return {"manifest": local.q.PIN, "version": "0.13.4", "elapsed_ns": 10, "response": {
        "model": local.q.MODEL, "done": True, "done_reason": "stop",
        "message": {"role": "assistant", "content": json.dumps(reply)},
        "prompt_eval_count": 10, "eval_count": 20}}


class LocalRequests(unittest.IsolatedAsyncioTestCase):
    def broker(self):
        return OneCompletion(local.LocalQwen(), ProposalBudget(),
                             probe.example(2)["messages"][0]["content"], "local only")

    async def test_exactly_one_native_response_with_usage_no_provider_pricing(self):
        broker = self.broker()
        event = {"type": "completion_request", "model": local.q.MODEL,
                 "prompt_sha256": broker.prompt_sha256}
        with patch.object(local, "_chat", side_effect=synthetic) as run:
            with self.assertRaises(AdmissionError):
                await broker.exchange(dict(event, model="deepseek-flash"))
            result = await broker.exchange(event)
            self.assertEqual(result["model"], local.q.MODEL)
            self.assertEqual(broker.metrics()["usage"]["total_tokens"], 30)
            self.assertEqual(broker.metrics()["usage_source"], "ollama")
            self.assertIsNone(broker.metrics()["estimated_micro_usd"])
            self.assertEqual(broker.metrics()["live_attempts"], 0)
            with self.assertRaises(AdmissionError):
                await broker.exchange(event)
            run.assert_awaited_once()

    async def test_unconfirmed_response_cannot_return_a_candidate(self):
        for change in ("model", "digest", "truncation", "tools", "unknown", "over", "timeout"):
            broker = self.broker()
            raw = synthetic(json.loads(broker.body))
            r = raw["response"]
            if change == "model":
                r["model"] = "deepseek-flash"
            elif change == "digest":
                raw["manifest"] = "0"*64
            elif change == "tools":
                r["message"]["tool_calls"] = [{"name": "anything"}]
            elif change == "unknown":
                del r["eval_count"]
            elif change == "over":
                r["eval_count"] = 1025
            elif change == "truncation":
                r["done_reason"] = "length"
            with self.subTest(change=change), patch.object(
                    local, "_chat", return_value=raw,
                    side_effect=TimeoutError if change == "timeout" else None) as run:
                with self.assertRaises(AdmissionError):
                    await broker.exchange({"type": "completion_request", "model": local.q.MODEL,
                                           "prompt_sha256": broker.prompt_sha256})
                run.assert_awaited_once()
                self.assertIsNone(broker.content)
                self.assertEqual(broker.calls, 1)

    def test_wrong_manifest_rejected_before_ollama(self):
        with TemporaryDirectory() as root:
            file = Path(root) / local.q.MANIFEST
            file.parent.mkdir(parents=True)
            file.write_text("{}")
            with self.assertRaises(ValueError):
                local.q.files(Path(root))

    def test_probe_checks_content_without_executing_it(self):
        msg = synthetic(probe.example(2))["response"]["message"]
        self.assertFalse(probe.check(msg, 2))
        self.assertFalse(probe.check({}, None))
        self.assertTrue(probe.check({"tool_calls": [{"function": {
            "name": "find_definition", "arguments": {"symbol": "invoice_total"}}}]}, None))


class LocalWorkflows(unittest.TestCase):
    def setUp(self):
        w = self.job = support.WorkerTests()
        self.addCleanup(w.doCleanups)
        with patch.object(support, "initialize", partial(support.initialize, local_model=True)):
            w.setUp()
        self.enterContext(patch("aetheros.workbench.worker._provider", side_effect=AssertionError))
        self.calls = self.enterContext(patch.object(local, "_chat", side_effect=synthetic))
        w.submit()

    def fetch(self, status=200, *, peer=False, method="GET"):
        w = self.job
        app = ApprovalWebApp(w.inbox, origin=ORIGIN, workflows=w.queue)
        actual, headers, raw, _ = asyncio.run(exchange(
            app, path="/api/workflows/" + w.identifier + "/patch",
            token=(w.peer if peer else w.grant).token, method=method,
        ))
        self.assertEqual(actual, status, raw[:130])
        self.assertIn(b"no-store", headers[b"cache-control"])
        self.assertNotIn(w.grant.token.encode(), raw)
        return json.loads(raw)

    def test_download_needs_approved_tested_delivery_and_fresh_owner(self):
        w = self.job
        self.fetch(404, peer=True)
        self.fetch(405, method="POST")
        self.fetch(409)
        w.reach("awaiting_edit")
        self.assertEqual(w.queue.list_workflows(w.principal)["mode"], "local_qwen")
        self.assertNotIn("reference", str(self.calls.call_args))
        w.decide()
        w.restart()
        w.reach("awaiting_test")
        w.decide()
        w.development(good=True)
        w.reach("awaiting_delivery")
        self.fetch(409)
        w.decide()
        w.reach("published")
        w.restart()
        bundle = self.fetch()
        self.assertEqual(bundle["generation"]["usage"]["total_tokens"], 30)
        self.calls.assert_awaited_once()
        trace = w.queue.trace(w.principal, w.identifier)
        self.assertEqual((trace["mode"], trace["dispatches"]), ("local_qwen", 3))
        self.assertNotIn("solution.py", str(trace))
        self.assertIn("No newline at end", bundle["patch"])
        self.assertTrue(restore(bundle)[1].endswith("return 1"))
        for key in ("base_commit", "draft_commit", "source_sha256", "tree", "patch_sha256", "manifest_sha256"):
            with self.assertRaises(ValueError):
                restore({**bundle, key: "a"*64})
        changed = deepcopy(bundle)
        changed["patch"] = bundle["patch"].replace("return 1", "return 2")
        changed["patch_sha256"] = digest(changed["patch"])
        with self.assertRaises(ValueError):
            restore(changed)
        record = {"draft_commit": bundle["draft_commit"], "reason": "incorrect"}
        for bad in ({"reason": "arbitrary text"}, {"draft_commit": "a"*40}, {"extra": "invalid"}):
            with self.assertRaises(ApprovalError):
                w.queue.feedback(w.principal, w.identifier, {**record, **bad})
        self.assertIsNone(w.queue.get_workflow(w.principal, w.identifier)["feedback"])
        with self.assertRaises(ApprovalError):
            w.queue.feedback(w.queue.credentials.authenticate(w.peer.token), w.identifier, record)
        receipt = w.queue.feedback(w.principal, w.identifier, record)
        self.assertEqual(receipt["feedback"]["reason"], "incorrect")
        w.restart()
        self.assertEqual(receipt, w.queue.feedback(w.principal, w.identifier, record))
        with self.assertRaises(ApprovalError):
            w.queue.feedback(w.principal, w.identifier, dict(record, reason="accepted"))
        self.assertEqual(w.queue.trace(w.principal, w.identifier), trace)
        self.fetch(404, peer=True)
        w.queue.credentials.revoke(w.grant.credential_id)
        self.fetch(401)

    def test_denial_never_yields_a_patch(self):
        w = self.job
        w.reach("awaiting_edit")
        w.decide(approve=False)
        w.reach("denied")
        self.fetch(409)
        self.assertEqual(w.queue.trace(w.principal, w.identifier)["dispatches"], 0)

    def test_no_fixture_fallback_or_retry_on_local_failure(self):
        self.calls.side_effect = TimeoutError
        w = self.job
        w.reach("unknown")
        w.restart()
        w.worker.step(w.identifier)
        self.calls.assert_awaited_once()
        self.assertEqual(w.job()["provider_attempts"], 1)
        self.fetch(409)
