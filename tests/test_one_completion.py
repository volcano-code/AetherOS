"""Offline broker contracts. Even the live accounting branch uses an in-memory peer."""

import asyncio
from dataclasses import replace
import hashlib
import json
import unittest
from unittest.mock import AsyncMock

from aetheros.integrations.hermes.completion import (
    AdmissionError, MAX_PROVIDER_BYTES, MODEL, OneCompletion, ProposalBudget, Provider,
    peak_micro_usd,
)
from aetheros.ledger.models import canonical_json


GOAL = "PRIVATE_GOAL 修复加法"
SYSTEM = "PRIVATE_SYSTEM"
EVENT = {
    "type": "completion_request", "model": MODEL,
    "prompt_sha256": hashlib.sha256(GOAL.encode()).hexdigest(),
}
USAGE = {"prompt_tokens": 109, "completion_tokens": 13, "total_tokens": 122}


def response(*, message=None, finish="stop", **fields):
    return canonical_json({
        "model": MODEL, "usage": USAGE,
        "choices": [{
            "finish_reason": finish,
            "message": {"role": "assistant", "content": "PRIVATE_RESULT", **(message or {})},
        }],
        **fields,
    }).encode()


class ProposalBudgetTests(unittest.TestCase):
    def test_closed_integer_limits_and_single_attempt_descriptor(self):
        limits = {
            "wall_seconds": 120, "request_bytes": 65536, "input_tokens": 70000,
            "output_tokens": 4096, "max_estimated_micro_usd": 50000,
        }
        self.assertEqual(ProposalBudget(**limits).descriptor(), {
            **limits, "version": 1, "attempts": 1, "iterations": 1, "requests": 1,
            "response_bytes": 128 * 1024,
        })
        for field, maximum in limits.items():
            for value in (True, 1.0, None, 0, -1, maximum + 1):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    ProposalBudget(**{field: value})

    def test_utf8_framing_and_peak_price_checked_before_any_call(self):
        fake = AsyncMock()
        provider = Provider(fake, live=True)
        request = OneCompletion(provider, ProposalBudget(), GOAL, SYSTEM)
        size = len(request.body)
        self.assertGreater(size, len(request.body.decode()))
        exact = ProposalBudget(request_bytes=size, input_tokens=size + 256)
        bound = peak_micro_usd(exact.input_tokens, exact.output_tokens)
        exact = replace(exact, max_estimated_micro_usd=bound)
        OneCompletion(provider, exact, GOAL, SYSTEM)
        for overrides, code in (
            ({"request_bytes": size - 1}, "input_budget"),
            ({"input_tokens": size + 255}, "input_budget"),
            ({"max_estimated_micro_usd": bound - 1}, "price_budget"),
        ):
            with self.subTest(overrides=overrides), self.assertRaisesRegex(AdmissionError, code):
                OneCompletion(provider, replace(exact, **overrides), GOAL, SYSTEM)
        fake.assert_not_called()


class OneCompletionTests(unittest.IsolatedAsyncioTestCase):
    async def reject(self, broker, code, event=EVENT):
        with self.assertRaises(AdmissionError) as error:
            await broker.exchange(event)
        self.assertEqual(str(error.exception), code)

    async def test_only_a_matching_signal_can_spend_one_host_built_request(self):
        fake = AsyncMock(return_value=response())
        broker = OneCompletion(Provider(fake), ProposalBudget(output_tokens=100), GOAL, SYSTEM)
        for changed in (
            {"model": "unreviewed"}, {"prompt_sha256": "a" * 64}, {"type": "retry"},
            {"messages": []}, {"endpoint": "https://example.invalid"}, {"tools": ["tool"]},
        ):
            await self.reject(broker, "unapproved_request", {**EVENT, **changed})
        fake.assert_not_called()
        await broker.exchange(EVENT)
        await self.reject(broker, "unapproved_request")
        fake.assert_awaited_once()
        self.assertEqual(json.loads(fake.await_args.args[0]), {
            "model": MODEL, "max_tokens": 100, "thinking": {"type": "disabled"},
            "stream": False, "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": GOAL}],
        })
        self.assertEqual(broker.provider.route, "offline-fixture-v1")
        self.assertEqual(broker.metrics()["usage_source"], "fixture")
        self.assertEqual(broker.metrics()["live_attempts"], 0)
        self.assertIsNone(broker.metrics()["estimated_micro_usd"])

    async def test_concurrent_replay_and_cancellation_do_not_refund_an_attempt(self):
        started = asyncio.Event()

        async def pending(_body):
            started.set()
            await asyncio.Future()

        fake = AsyncMock(side_effect=pending)
        broker = OneCompletion(Provider(fake, live=True), ProposalBudget(), GOAL, SYSTEM)
        first = asyncio.create_task(broker.exchange(EVENT))
        await asyncio.wait_for(started.wait(), timeout=2)
        await self.reject(broker, "unapproved_request")
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await first
        await self.reject(broker, "unapproved_request")
        fake.assert_awaited_once()
        self.assertEqual(broker.metrics()["live_attempts"], 1)
        self.assertIsNone(broker.metrics()["billed_cost"])
        self.assertIsNone(broker.metrics()["usage"])

    async def test_transport_errors_are_redacted_and_never_retried(self):
        fake = AsyncMock(side_effect=RuntimeError("PRIVATE_CREDENTIAL"))
        broker = OneCompletion(Provider(fake, live=True), ProposalBudget(), GOAL, SYSTEM)
        await self.reject(broker, "provider_failure")
        await self.reject(broker, "unapproved_request")
        fake.assert_awaited_once()
        metrics = broker.metrics()
        self.assertNotIn("PRIVATE", canonical_json(metrics))
        self.assertGreaterEqual(metrics["provider_ms"], 0)
        self.assertEqual(metrics["provider_attempts"], 1)
        self.assertEqual(metrics["usage_source"], "unavailable")
        self.assertIsNone(metrics["estimated_micro_usd"])

    async def test_provider_usage_is_detached_redacted_and_separate_from_billing(self):
        fake = AsyncMock(return_value=response(
            message={"reasoning_content": "HIDDEN_REASONING"}, id="HIDDEN_ID",
            usage={**USAGE, "detail": "HIDDEN_DETAIL"},
        ))
        broker = OneCompletion(Provider(fake, live=True), ProposalBudget(), GOAL, SYSTEM)
        result = await broker.exchange(EVENT)
        self.assertEqual(broker.provider.route, "deepseek-flash-v1")
        self.assertEqual(result["choices"][0]["message"]["content"], "PRIVATE_RESULT")
        self.assertNotIn("HIDDEN", canonical_json(result))
        metrics = broker.metrics()
        self.assertEqual(metrics["usage"], USAGE)
        self.assertEqual(metrics["usage_source"], "provider")
        self.assertEqual(metrics["estimated_micro_usd"], 49)
        self.assertEqual(metrics["price_basis"], "deepseek-flash-peak-2026-12-12")
        self.assertIsNone(metrics["billed_cost"])
        self.assertNotIn("PRIVATE", canonical_json(metrics))
        self.assertNotIn("HIDDEN", canonical_json(metrics))
        result["usage"].clear()
        metrics["usage"].clear()
        self.assertEqual(broker.metrics()["usage"], USAGE)

    async def test_raw_response_limit_json_protocol_and_model_identity(self):
        raw = response()
        exact = raw.ljust(MAX_PROVIDER_BYTES)
        accepted = OneCompletion(Provider(AsyncMock(return_value=exact)), ProposalBudget(), GOAL, SYSTEM)
        await accepted.exchange(EVENT)
        for payload, code in (
            (exact + b" ", "provider_response_limit"), (raw.decode(), "provider_response_limit"),
            (b"\xff", "provider_protocol"), (b"{}", "provider_protocol"),
            (b'{"model":"other",' + raw[1:], "provider_protocol"),
            (b'{"extra":NaN,' + raw[1:], "provider_protocol"),
            (response(model="PRIVATE_OTHER_MODEL"), "model_mismatch"),
            (response(choices=[]), "multiple_choices"),
            (response(choices=[{}, {}]), "multiple_choices"),
        ):
            fake = AsyncMock(return_value=payload)
            broker = OneCompletion(Provider(fake), ProposalBudget(), GOAL, SYSTEM)
            await self.reject(broker, code)
            await self.reject(broker, "unapproved_request")
            fake.assert_awaited_once()
            self.assertIsNone(broker.content)

    async def test_refusals_truncation_and_unapproved_tools_preserve_valid_usage(self):
        for raw in (
            response(finish="length"), response(message={"role": "system"}),
            response(message={"tool_calls": [{"name": "PRIVATE_TOOL"}]}),
            response(message={"function_call": {"name": "PRIVATE_TOOL"}}),
            response(message={"refusal": "PRIVATE_REASON"}), response(message={"content": ""}),
            response(message={"content": "é" * 32769}),
        ):
            broker = OneCompletion(Provider(AsyncMock(return_value=raw), live=True),
                                   ProposalBudget(), GOAL, SYSTEM)
            await self.reject(broker, "invalid_completion")
            self.assertIsNone(broker.content)
            self.assertEqual(broker.metrics()["usage"], USAGE)
            self.assertEqual(broker.metrics()["estimated_micro_usd"], 49)

    async def test_missing_usage_never_becomes_zero_or_successful_live_accounting(self):
        for live in (False, True):
            fake = AsyncMock(return_value=response(usage=None))
            broker = OneCompletion(Provider(fake, live=live), ProposalBudget(), GOAL, SYSTEM)
            if live:
                await self.reject(broker, "missing_usage")
                self.assertIsNone(broker.content)
            else:
                await broker.exchange(EVENT)
            self.assertEqual(broker.metrics()["usage_source"], "unavailable")
            self.assertIsNone(broker.metrics()["usage"])
            self.assertIsNone(broker.metrics()["estimated_micro_usd"])

    async def test_malformed_usage_cannot_be_reported_as_verified(self):
        for usage in (
            {**USAGE, "prompt_tokens": True, "total_tokens": 14},
            {**USAGE, "completion_tokens": 13.0}, {**USAGE, "total_tokens": 123},
            {**USAGE, "completion_tokens": 0, "total_tokens": 109},
            {**USAGE, "prompt_tokens": 2**31, "total_tokens": 2**31 + 13},
        ):
            broker = OneCompletion(Provider(AsyncMock(return_value=response(usage=usage)), live=True),
                                   ProposalBudget(), GOAL, SYSTEM)
            await self.reject(broker, "invalid_usage")
            self.assertIsNone(broker.metrics()["usage"])
            self.assertIsNone(broker.content)

    async def test_provider_token_overrun_preserves_reported_usage_but_releases_no_result(self):
        for inputs, outputs in ((10001, 13), (109, 1025)):
            usage = {"prompt_tokens": inputs, "completion_tokens": outputs, "total_tokens": inputs + outputs}
            fake = AsyncMock(return_value=response(usage=usage))
            broker = OneCompletion(Provider(fake, live=True), ProposalBudget(), GOAL, SYSTEM)
            await self.reject(broker, "token_budget")
            self.assertEqual(broker.metrics()["usage"], usage)
            self.assertEqual(broker.metrics()["estimated_micro_usd"], peak_micro_usd(inputs, outputs))
            self.assertIsNone(broker.content)
            await self.reject(broker, "unapproved_request")
            fake.assert_awaited_once()
