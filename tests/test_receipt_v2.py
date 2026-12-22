"""Offline simulation of the native worker and Hermes lifecycle, no model calls."""

from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from aetheros.history import receipt_v2 as v

GOAL = '{"issue":"Name a file","reply":{"action":null,"version":2}}'
CONTENT = '{"action":"read","version":2}'


def fixture():
    return dict(manifest=v.local.q.PIN, version="0.13.4", elapsed_ns=2000,
                response=dict(model=v.local.q.MODEL, done=True, done_reason="stop",
                              message=dict(role="assistant", content=CONTENT),
                              prompt_eval_count=512, eval_count=256))


def event(broker):
    return dict(type="completion_request", model=broker.model, prompt_sha256=broker.prompt_sha256)


async def runtime(request, broker, evidence):
    evidence["session_sha256"] = "a"*64
    try:
        await broker.exchange(event(broker))
        evidence.update(requests=1)
    finally:
        evidence.update(termination_confirmed=True, cleanup_confirmed=True)


class LocalReceipt(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.raw = fixture()
        self.chat = self.enterContext(patch.object(v.local, "_chat", return_value=self.raw))
        self.run = self.enterContext(patch.object(v.DockerProposalRuntime, "run", side_effect=runtime))

    async def test_one_local_dispatch_and_replay(self):
        turn = await v.generate(GOAL, system="offline")
        self.run.assert_awaited_once()
        self.chat.assert_awaited_once()
        payload = self.chat.await_args.args[0]
        self.assertEqual(payload["model"], v.local.q.MODEL)
        self.assertEqual(payload["options"]["num_predict"], 256)
        self.assertEqual(turn["response"], CONTENT)
        self.assertEqual(turn["metrics"]["usage"]["total_tokens"], 768)
        v.check_turn(turn, GOAL)
        with self.assertRaises(ValueError):
            v.check_turn(turn, GOAL, output_tokens=192)
        for container, key, val in [("runtime", "requests", True), ("runtime", "cleanup_confirmed", False),
                                    ("metrics", "live_attempts", False), ("metrics", "billed_cost", 0)]:
            bad = deepcopy(turn)
            bad[container][key] = val
            with self.assertRaises(ValueError):
                v.check_turn(bad, GOAL)
        with self.assertRaises(ValueError):
            v.check_turn(dict(turn, response=CONTENT + " "), GOAL)
        with self.assertRaises(ValueError):
            v.check_turn(turn, GOAL + " ")

    async def test_length_retains_usage_but_never_returns_content(self):
        # Even parseable content with a length finish cannot be used for an edit.
        self.raw["response"]["done_reason"] = "length"
        with self.assertRaises(v.ReceiptError) as caught:
            await v.generate(GOAL, system="offline")
        err = caught.exception
        self.assertEqual(err.category, "output_truncated")
        self.assertEqual(err.usage, dict(prompt_tokens=512, completion_tokens=256, total_tokens=768))
        self.assertTrue(err.runtime["cleanup_confirmed"])
        self.assertIsInstance(err.provider_ms, int)
        self.assertNotIn(CONTENT, str(err))
        self.chat.assert_awaited_once()

    async def test_uncorrelated_calls_cannot_claim_usage(self):
        for loc, key, value, category in [
            ("", "manifest", "fake", "identity_mismatch"), ("", "version", 7, "identity_mismatch"),
            ("", "elapsed_ns", True, "invalid_timing"), ("response", "done", 1, "unconfirmed_completion"),
            ("response", "model", "mismatch", "identity_mismatch"),
            ("response", "prompt_eval_count", True, "invalid_counters"),
            ("response", "eval_count", 0, "invalid_counters"),
            ("response", "eval_count", 257, "invalid_counters"),
            ("response", "prompt_eval_count", 8000, "invalid_counters"),
        ]:
            with self.subTest(key=key), self.assertRaises(v.ReceiptError) as caught:
                raw = fixture()
                raw["response"]["done_reason"] = "length"
                (raw[loc] if loc else raw)[key] = value
                self.chat.return_value = raw
                await v.generate(GOAL, system="offline")
            self.assertEqual(caught.exception.category, category)
            self.assertIsNone(caught.exception.usage)

    async def test_partial_and_malformed_payloads_are_not_actions(self):
        msg = self.raw["response"]["message"]
        for text in ('{"action":', '{"action":"stop"}', '{"action":0,"version":2}',
                     '{"action":"read","action":"edit","version":2}', '{"action":"read","version":3}'):
            msg["content"] = text
            with self.assertRaisesRegex(v.ReceiptError, "invalid_reply") as caught:
                await v.generate(GOAL, system="offline")
            self.assertEqual(caught.exception.usage["total_tokens"], 768)
        msg.update(content=CONTENT, tool_calls=[{}])
        with self.assertRaisesRegex(v.ReceiptError, "unexpected_action"):
            await v.generate(GOAL, system="offline")
        self.raw["response"]["done_reason"] = None
        with self.assertRaisesRegex(v.ReceiptError, "unexpected_finish"):
            await v.generate(GOAL, system="offline")

    async def test_timeout_or_launch_failure_never_conjures_counters(self):
        for exc, category in [(TimeoutError(), "timeout"), (ValueError("unclean local response"),
                              "worker_failed"), (ValueError("raw private text"), "local_transport")]:
            self.chat.side_effect = exc
            with self.assertRaisesRegex(v.ReceiptError, category) as caught:
                await v.generate(GOAL, system="offline")
            self.assertIsNone(caught.exception.usage)
            self.assertTrue(caught.exception.runtime["termination_confirmed"])

    async def test_incomplete_hermes_cleanup_rejects_valid_worker_response(self):
        async def interrupted(request, broker, evidence):
            await runtime(request, broker, evidence)
            evidence["cleanup_confirmed"] = False

        self.run.side_effect = interrupted
        with self.assertRaisesRegex(v.ReceiptError, "invalid_runtime") as caught:
            await v.generate(GOAL, system="offline")
        self.assertEqual(caught.exception.usage["total_tokens"], 768)
        self.assertFalse(caught.exception.runtime["cleanup_confirmed"])

    async def test_unapproved_goal_and_duplicates(self):
        broker = v._LocalTurn(GOAL, "offline", v._budget(256))
        with self.assertRaisesRegex(v.ReceiptError, "unapproved_request"):
            await broker.exchange(dict(event(broker), model="unapproved"))
        self.chat.assert_not_awaited()
        await broker.exchange(event(broker))
        with self.assertRaisesRegex(v.ReceiptError, "unapproved_request"):
            await broker.exchange(event(broker))
        self.chat.assert_awaited_once()

    async def test_strict_local_policy_before_dispatch(self):
        policy = json.loads(json.dumps(v.policy(output_tokens=192)))
        self.assertEqual(policy["budget"]["output_tokens"], 192)
        self.assertFalse(policy["fallback"])
        self.assertEqual(policy["local"]["network"], "none")
        for limit in (True, 0, 257, 1.5):
            with self.assertRaises(ValueError):
                await v.generate(GOAL, system="offline", output_tokens=limit)
        with self.assertRaisesRegex(v.ReceiptError, "input_budget"):
            await v.generate(GOAL, system="a"*8192)
        with self.assertRaisesRegex(v.ReceiptError, "invalid_request"):
            await v.generate('{"reply":[]}', system="offline")
        self.run.assert_not_awaited()
        self.chat.assert_not_awaited()
