"""Exercise the OpenAI agent with in-memory tool peers and scripted HTTP bodies."""

from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from aetheros.evaluation.agent_cases import DEMOS, PUBLIC, RULE, references
from aetheros.integrations.github import GitHubIssueSnapshot
from aetheros.integrations.hermes.completion import AdmissionError, ProposalBudget
from aetheros.ledger import SQLiteEventStore
from aetheros.retrieval.index import Index
from aetheros.retrieval.protocol import invoke
from aetheros.tasks import agent_turn, openai_agent as agent
from aetheros.tasks.model_proposal import ProposalContext, ProposalRejected
from aetheros.tasks.openai_smoke import OpenAICompletion


@contextmanager
def peer(image, files, target, revision, cancel):
    index = Index(files, target)
    assert index.revision == revision and not any("test" in path for path in files)
    yield SimpleNamespace(image_id=image, cancel=cancel,
                          call=lambda name, args: invoke(index, name, args))


def context(case):
    date = "2026-12-21T00:00:00Z"
    issue = GitHubIssueSnapshot(
        "fixture/issue-export", 42, 99, 23, "https://github.com/fixture/issue-export/issues/23",
        "TITLE_MARKER", case.issue, "open", 1, "fixture", date, date, False,
    )
    return ProposalContext(issue, "a" * 40, case.path, case.before, "TASK_MARKER")


def action(name, **arguments):
    call = {"id": "call_123", "type": "function",
            "function": {"name": name, "arguments": json.dumps(arguments)}}
    return {"model": OpenAICompletion.model,
            "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            "choices": [{"finish_reason": "tool_calls", "message": {
                "role": "assistant", "content": None, "tool_calls": [call],
            }}]}


def event(ctx):
    return {"type": "completion_request", "model": "aetheros-openai-agent-v1",
            "prompt_sha256": sha256(ctx.prompt().encode()).hexdigest()}


class OpenAIAgentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.case = DEMOS["refund_east"]
        self.ctx = context(self.case)
        self.workflow = SimpleNamespace(
            harness=agent.HARNESS, case_id=self.case.slug, owner="OWNER_MARKER",
            store=self.enterContext(SQLiteEventStore()),
        )
        self.budget = ProposalBudget(max_estimated_micro_usd=13120)
        self.send = AsyncMock()
        self.provider = SimpleNamespace(complete=self.send, cancelled=lambda: False, live=False)
        self.enterContext(patch("scripts.ci.retrieval_transport.connect", peer))

    def broker(self, *replies):
        self.send.reset_mock()
        self.send.side_effect = [json.dumps(r).encode() if isinstance(r, dict) else r for r in replies]
        return agent.OpenAIAgentTurn(self.provider, self.workflow, self.ctx, self.budget)

    async def test_search_read_propose_serially_with_host_binding(self):
        broker = self.broker(action("search"), action("read", rank=1),
                             action("propose", replacement=self.case.reference,
                                    explanation="EXPLANATION_MARKER"))
        reply = await broker.exchange(event(self.ctx))
        self.assertEqual(reply["model"], broker.bridge_model)
        self.assertEqual(reply["choices"][0]["message"]["content"], broker.content)
        self.assertEqual(self.ctx.parse(broker.content).replacement, self.case.reference)
        self.assertEqual((broker.calls, self.send.await_count), (1, 3))
        requests = [json.loads(call.args[0]) for call in self.send.await_args_list]
        self.assertEqual(json.loads(broker.body), requests[0])
        for request, allowed in zip(requests, ({"search", "propose", "stop"},
                                               {"read", "propose", "stop"},
                                               {"propose", "stop"}), strict=True):
            self.assertEqual(request["model"], OpenAICompletion.model)
            self.assertEqual(request["tool_choice"], "required")
            self.assertLessEqual(request["max_completion_tokens"], 1024)
            for flag in ("parallel_tool_calls", "stream", "store"):
                self.assertIs(request[flag], False)
            tools = [tool["function"] for tool in request["tools"]]
            self.assertEqual({tool["name"] for tool in tools}, allowed)
            for tool in tools:
                self.assertIs(tool["strict"], True)
                params = tool["parameters"]
                self.assertIs(params["additionalProperties"], False)
                self.assertEqual(set(params["required"]), set(params["properties"]))
            self.assertEqual(request["messages"][0]["content"], agent_turn.HARNESS.system_prompt)
            state = json.loads(request["messages"][-1]["content"])
            self.assertEqual(state["issue"], {"source": self.case.before, "path": self.case.path,
                                              "body": self.case.issue})
            for excluded in ("OWNER_MARKER", "TASK_MARKER", "TITLE_MARKER", self.ctx.digest,
                             self.case.independent.inputs, "tests/test_contract.py"):
                self.assertNotIn(excluded, str(request))
        evidence = references(self.case)[RULE].rstrip("\n")
        self.assertNotIn("Merchant refund policy:", str(requests[:2]))
        self.assertEqual(evidence, state["evidence"][0]["text"])
        metrics = broker.metrics()
        self.assertEqual([s["action"] for s in metrics["agent_steps"]], ["search", "read", "propose"])
        self.assertEqual(metrics["usage"], {"prompt_tokens": 300, "completion_tokens": 150,
                                            "total_tokens": 450})
        self.assertEqual(metrics["usage_source"], "fixture")
        self.assertEqual((metrics["provider_attempts"], metrics["live_attempts"]), (3, 0))
        self.assertIsNone(metrics["estimated_micro_usd"])
        self.assertGreaterEqual(metrics["provider_ms"], 0)
        for excluded in ("EXPLANATION_MARKER", "Merchant refund policy:", "OWNER_MARKER"):
            self.assertNotIn(excluded, str(metrics))

    async def test_invalid_or_replayed_bridge_signal_never_spends(self):
        broker = self.broker(action("stop", reason="unsupported"))
        for change in ({"model": broker.model}, {"prompt_sha256": "0" * 64}, {"messages": []}):
            with self.assertRaisesRegex(AdmissionError, "unapproved_request"):
                await broker.exchange({**event(self.ctx), **change})
        self.send.assert_not_awaited()
        await broker.exchange(event(self.ctx))
        with self.assertRaisesRegex(AdmissionError, "unapproved_request"):
            await broker.exchange(event(self.ctx))
        self.send.assert_awaited_once()

    async def test_empty_policy_can_stop_without_proposing(self):
        case = DEMOS["refund_missing"]
        self.ctx, self.workflow.case_id = context(case), case.slug
        broker = self.broker(action("search"), action("stop", reason="missing_evidence"))
        await broker.exchange(event(self.ctx))
        self.assertEqual(broker.stop, "missing_evidence")
        self.assertEqual(json.loads(broker.content), {"stop": broker.stop})
        self.assertEqual(self.send.await_count, 2)

    async def test_cancel_before_or_after_provider_never_dispatches_search(self):
        for before in (True, False):
            with self.subTest(before=before), patch("scripts.ci.retrieval_transport.connect") as tool:
                self.provider.cancelled = lambda: before or self.send.await_count > 0
                broker = self.broker(action("search"))
                with self.assertRaisesRegex(ProposalRejected, "cancel_requested"):
                    await broker.exchange(event(self.ctx))
                self.assertEqual(self.send.await_count, int(not before))
                tool.assert_not_called()

    async def test_closed_actions_and_missing_evidence(self):
        for replies in (
            [action("propose", replacement=self.case.reference, explanation="No read")],
            [action("write", path="solution.py")],
            [action("search", query="different scope")],
            [action("read", rank=1)],
            [action("stop", reason="other")],
            [action("search"), action("read", rank=True)],
            [action("search"), action("read", rank=99)],
            [action("search"), action("search")],
            [action("search"), action("read", rank=1), action("read", rank=1)],
        ):
            with self.subTest(replies=replies):
                broker = self.broker(*replies)
                with self.assertRaises(ProposalRejected):
                    await broker.exchange(event(self.ctx))
                self.assertIsNone(broker.content)
                self.assertEqual(self.send.await_count, len(replies))

    async def test_refusal_malformed_arguments_or_parallel_actions_are_not_executed(self):
        for kind in ("refusal", "duplicate_key", "multiple", "length"):
            with self.subTest(kind=kind), patch("scripts.ci.retrieval_transport.connect") as tool:
                response = action("search")
                choice = response["choices"][0]
                message = choice["message"]
                if kind == "refusal":
                    message["refusal"] = "PRIVATE_REASON"
                elif kind == "duplicate_key":
                    message["tool_calls"][0]["function"] = {
                        "name": "stop", "arguments": '{"reason":"budget","reason":"unsupported"}',
                    }
                elif kind == "multiple":
                    message["tool_calls"] *= 2
                else:
                    choice["finish_reason"] = "length"
                broker = self.broker(response)
                with self.assertRaisesRegex(ProposalRejected, "invalid_action"):
                    await broker.exchange(event(self.ctx))
                self.send.assert_awaited_once()
                tool.assert_not_called()
                self.assertNotIn("PRIVATE_REASON", str(broker.metrics()))

    async def test_invalid_provider_response_or_budget_overrun_consumes_one_attempt(self):
        base = action("stop", reason="unsupported")
        for response, code in (
            (RuntimeError("PRIVATE_FAILURE"), "provider_failure"),
            ({**base, "model": "unapproved"}, "model_mismatch"),
            ({k: v for k, v in base.items() if k != "usage"}, "missing_usage"),
            ({**base, "usage": {**base["usage"], "total_tokens": 1}}, "invalid_usage"),
            ({**base, "usage": {"prompt_tokens": 100, "completion_tokens": 1025,
                                "total_tokens": 1125}}, "token_budget"),
        ):
            with self.subTest(code=code):
                broker = self.broker(response)
                with self.assertRaisesRegex(AdmissionError, code):
                    await broker.exchange(event(self.ctx))
                with self.assertRaisesRegex(AdmissionError, "unapproved_request"):
                    await broker.exchange(event(self.ctx))
                self.send.assert_awaited_once()
                self.assertNotIn("PRIVATE_FAILURE", str(broker.metrics()))

    async def test_four_step_price_preflight_and_scripted_live_accounting(self):
        self.provider.live = True  # Only changes accounting. Transport is always AsyncMock.
        limits = agent.limits(self.budget)
        self.assertEqual(limits["requests"], 4)
        self.assertEqual(limits["input_tokens"], 40000)
        self.assertEqual(limits["output_tokens"], 4096)
        self.budget = replace(self.budget, max_estimated_micro_usd=13119)
        with self.assertRaisesRegex(AdmissionError, "price_budget"):
            self.broker()
        self.send.assert_not_awaited()
        self.budget = replace(self.budget, max_estimated_micro_usd=13120)
        broker = self.broker(action("stop", reason="budget"))
        await broker.exchange(event(self.ctx))
        self.assertEqual(broker.metrics()["estimated_micro_usd"], 83)
        self.assertEqual(broker.metrics()["live_attempts"], 1)
        self.assertIsNone(broker.metrics()["billed_cost"])

    async def test_missing_usage_after_search_does_not_fabricate_totals(self):
        stopped = action("stop", reason="conflict")
        del stopped["usage"]
        broker = self.broker(action("search"), stopped)
        with self.assertRaisesRegex(AdmissionError, "missing_usage"):
            await broker.exchange(event(self.ctx))
        metrics = broker.metrics()
        self.assertEqual(metrics["provider_attempts"], 2)
        self.assertEqual(metrics["agent_steps"][0]["usage"]["total_tokens"], 150)
        self.assertEqual(metrics["usage_source"], "unavailable")
        self.assertIsNone(metrics["usage"])
        self.assertIsNone(metrics["estimated_micro_usd"])

    def test_oversized_request_is_blocked_before_transport(self):
        self.budget = replace(self.budget, request_bytes=64)
        with self.assertRaisesRegex(AdmissionError, "input_budget"):
            self.broker()
        self.send.assert_not_awaited()

    def test_non_demo_and_changed_source_never_reach_provider(self):
        for case in (PUBLIC["config"], self.case):
            self.workflow.case_id = case.slug
            self.ctx = context(case)
            if case is self.case:
                self.ctx = replace(self.ctx, source="changed")
            with self.assertRaisesRegex(AdmissionError, "agent_context_mismatch"):
                self.broker()
            self.send.assert_not_awaited()
