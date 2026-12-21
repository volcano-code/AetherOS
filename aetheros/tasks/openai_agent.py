"""One correlated Hermes turn with bounded OpenAI function calls on public demos."""

import asyncio
from contextlib import ExitStack
from copy import deepcopy
from hashlib import sha256
from time import monotonic

from aetheros.effects.gateway import content_digest
from aetheros.evaluation.agent_cases import DEMOS, RULE
from aetheros.harness import HarnessSpec
from aetheros.integrations.hermes.completion import AdmissionError, MAX_PROVIDER_BYTES
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.ledger.models import canonical_json
from . import agent_turn
from .model_proposal import ProposalRejected
from .openai_smoke import OpenAICompletion, micro_usd

ROUTE = "openai-gpt-5.4-nano-agent-v1"
HARNESS = HarnessSpec("openai-agent", agent_turn.HARNESS.system_prompt, model_route=ROUTE)
MAX_STEPS = agent_turn.STEPS
_TOKENS = ("prompt_tokens", "completion_tokens", "total_tokens")


def limits(budget):
    """The deadline and monetary ceiling cover the entire turn, including MCP."""
    output = min(1024, budget.output_tokens)
    per_step = {**budget.descriptor(), "output_tokens": output,
                "max_estimated_micro_usd": micro_usd(budget.input_tokens, output)}
    return {
        **budget.descriptor(), "version": 2, "requests": MAX_STEPS, "attempts": MAX_STEPS,
        "input_tokens": budget.input_tokens * MAX_STEPS, "output_tokens": output * MAX_STEPS,
        "request_bytes": budget.request_bytes * MAX_STEPS,
        "response_bytes": MAX_PROVIDER_BYTES * MAX_STEPS,
        "searches": 1, "reads": 2, "per_step": per_step,
    }


def _completion(raw, model):
    if type(raw) is not bytes or len(raw) > MAX_PROVIDER_BYTES:
        raise AdmissionError("provider_response_limit")
    try:
        data = parse_protocol_json(raw)
    except (ValueError, RecursionError):
        raise AdmissionError("provider_protocol") from None
    if type(data) is not dict or "error" in data:
        raise AdmissionError("provider_protocol")
    if data.get("model") != model:
        raise AdmissionError("model_mismatch")
    usage = data.get("usage")
    if usage is None:
        raise AdmissionError("missing_usage")
    if (type(usage) is not dict or any(type(usage.get(k)) is not int or not 0 < usage[k] < 2**31
                                       for k in _TOKENS)
            or usage["total_tokens"] != usage["prompt_tokens"] + usage["completion_tokens"]):
        raise AdmissionError("invalid_usage")
    return data.get("choices"), {k: usage[k] for k in _TOKENS}


def _action(choices, allowed):
    if (type(choices) is not list or len(choices) != 1 or type(choices[0]) is not dict
            or choices[0].get("finish_reason") != "tool_calls"):
        raise ProposalRejected("invalid_action")
    message = choices[0].get("message")
    if (type(message) is not dict or message.get("role") != "assistant"
            or message.get("content") not in (None, "") or message.get("refusal") is not None
            or message.get("function_call") is not None):
        raise ProposalRejected("invalid_action")
    calls = message.get("tool_calls")
    if (type(calls) is not list or len(calls) != 1 or type(calls[0]) is not dict
            or set(calls[0]) != {"id", "type", "function"} or calls[0]["type"] != "function"
            or type(calls[0]["id"]) is not str or not calls[0]["id"].strip()):
        raise ProposalRejected("invalid_action")
    function = calls[0]["function"]
    if (type(function) is not dict or set(function) != {"name", "arguments"}
            or type(function["name"]) is not str or function["name"] not in allowed
            or type(function["arguments"]) is not str):
        raise ProposalRejected("invalid_action")
    try:
        args = parse_protocol_json(function["arguments"].encode())
        # Reject unencodable strings before making any digest or bridge frame.
        canonical_json(args).encode()
    except (ValueError, RecursionError, TypeError):
        raise ProposalRejected("invalid_action") from None
    return agent_turn.parse_action({"tool_calls": [{"function": {
        "name": function["name"], "arguments": args,
    }}]})


class OpenAIAgentTurn(agent_turn.AgentTurn):
    """Reuse host-built read requests and receipts, never the local inference client."""

    local = False
    model = OpenAICompletion.model
    bridge_model = "aetheros-openai-agent-v1"

    def __init__(self, provider, workflow, context, budget):
        self.provider, self.workflow, self.budget = provider, workflow, budget
        self.case = DEMOS.get(workflow.case_id)
        if (self.case is None or workflow.harness != HARNESS or context.repair is not None
                or context.source != self.case.before or context.issue.body != self.case.issue
                or context.path != self.case.path):
            raise AdmissionError("agent_context_mismatch")
        self.per_step = limits(budget)["per_step"]
        if MAX_STEPS * self.per_step["max_estimated_micro_usd"] > budget.max_estimated_micro_usd:
            raise AdmissionError("price_budget")
        self.context = context
        self.task_id = context.task_id
        goal = context.prompt().encode()
        self.goal = self.prompt_sha256 = sha256(goal).hexdigest()
        self.prompt = parse_protocol_json(goal)
        # Correlation IDs, issue metadata and reply bindings stay on the host.
        self.prompt["input"] = {k: self.prompt["input"][k] for k in ("source", "path", "body")}
        self.files, self.index = agent_turn.snapshot(self.case)
        self.steps, self.reads = [], {}
        self.hits = self.session = self.content = self.stop = None
        self.calls = self._cost = 0
        self.body = self._encode(self._request())

    def _request(self):
        state = super()._request()
        tools = [{"type": "function", "function": {**tool["function"], "strict": True}}
                 for tool in state["tools"]]
        return {
            "model": self.model, "messages": state["messages"], "tools": tools,
            "tool_choice": "required", "parallel_tool_calls": False,
            "max_completion_tokens": self.per_step["output_tokens"], "store": False, "stream": False,
        }

    def _encode(self, request):
        body = canonical_json(request).encode()
        if len(body) > min(self.budget.request_bytes, self.budget.input_tokens - 256):
            raise AdmissionError("input_budget")
        return body

    async def _call(self, request):
        data = self._encode(request)
        if self._cost + self.per_step["max_estimated_micro_usd"] > self.budget.max_estimated_micro_usd:
            raise AdmissionError("price_budget")
        step = {"request_sha256": sha256(data).hexdigest(), "request_bytes": len(data)}
        self.steps.append(step)
        start = monotonic()
        try:
            raw = await self.provider.complete(data)
        except Exception:
            raise AdmissionError("provider_failure") from None
        finally:
            step["provider_ms"] = int((monotonic() - start) * 1000)
        choices, usage = _completion(raw, self.model)
        step["usage"] = usage
        cost = micro_usd(usage["prompt_tokens"], usage["completion_tokens"])
        self._cost += cost
        if self.provider.live:
            step["estimated_micro_usd"] = cost
        if (usage["prompt_tokens"] > self.budget.input_tokens
                or usage["completion_tokens"] > self.per_step["output_tokens"]):
            raise AdmissionError("token_budget")
        if self._cost > self.budget.max_estimated_micro_usd:
            raise AdmissionError("price_budget")
        self._check()
        name, args = _action(choices, {t["function"]["name"] for t in request["tools"]})
        step.update(action=name, output_digest=content_digest({"name": name, "arguments": args}))
        return name, args, step

    async def _run(self, stack):
        while len(self.steps) < MAX_STEPS:
            self._check()
            name, args, step = await self._call(self._request())
            if name == "stop":
                self.stop = step["reason"] = args["reason"]
                return canonical_json({"stop": self.stop})
            if name == "propose":
                if not any(hit["path"] == RULE for hit in self.reads.values()):
                    raise ProposalRejected("missing_evidence")
                result = canonical_json({**self.prompt["reply"], **args})
                self.context.parse(result)
                return result
            self._observe(stack, name, args, step)
        raise ProposalRejected("step_limit")

    async def exchange(self, event):
        expected = {"type": "completion_request", "model": self.bridge_model,
                    "prompt_sha256": self.goal}
        if self.calls or event != expected:
            raise AdmissionError("unapproved_request")
        self.calls = 1
        try:
            async with asyncio.timeout(self.budget.wall_seconds):
                with ExitStack() as stack:
                    self.content = await self._run(stack)
        except TimeoutError:
            raise AdmissionError("deadline") from None
        except (AdmissionError, ProposalRejected):
            raise
        except Exception:
            raise AdmissionError("agent_failure") from None
        return {"id": "chatcmpl-aetheros", "object": "chat.completion", "created": 1,
                "model": self.bridge_model, "usage": self.metrics()["usage"],
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": self.content}}]}

    def metrics(self):
        live = self.provider.live
        usage = None
        if self.steps and all("usage" in step for step in self.steps):
            usage = {k: sum(step["usage"][k] for step in self.steps) for k in _TOKENS}
        return {
            "provider_attempts": len(self.steps), "live_attempts": len(self.steps) if live else 0,
            "provider_ms": sum(step["provider_ms"] for step in self.steps),
            "usage": usage, "usage_source": ("provider" if live else "fixture") if usage else "unavailable",
            "agent_steps": deepcopy(self.steps), "agent_revision": self.index.revision,
            "estimated_micro_usd": self._cost if live and usage else None,
            "price_basis": "openai-gpt-5.4-nano-standard-2026-12-21" if live else None,
            "billed_cost": None,
        }
