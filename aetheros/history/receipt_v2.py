"""R4-07 local one-shot completion. Keep the frozen R4-05 transport and evidence intact."""

import asyncio
from hashlib import sha256
import re
from subprocess import TimeoutExpired
from time import monotonic_ns
from uuid import uuid4

from aetheros.integrations.hermes import local_qwen as local
from aetheros.integrations.hermes.completion import AdmissionError, OneCompletion, ProposalBudget
from aetheros.integrations.hermes.proposal_runtime import DockerProposalRuntime, bridge_digest
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from .proposal import HERMES

MAX_OUTPUT = 256
CONTEXT = local.q.OPTIONS["num_ctx"]


def _budget(output_tokens):
    if type(output_tokens) is not int or not 1 <= output_tokens <= MAX_OUTPUT:
        raise ValueError("invalid local output limit")
    return ProposalBudget(wall_seconds=120, input_tokens=CONTEXT, request_bytes=CONTEXT - 256,
                          output_tokens=output_tokens)


def policy(*, output_tokens=MAX_OUTPUT):
    return dict(version="R4-07", hermes=HERMES, bridge=bridge_digest(), local=local.profile(),
                budget=_budget(output_tokens).descriptor(), paid_calls=0, fallback=False,
                accepted_finish="stop", partial_content=False)


class ReceiptError(RuntimeError):
    """Only fixed diagnostics and verified counters may leave a failed turn."""

    def __init__(self, category, usage=None):
        super().__init__(category)
        self.category = category
        self.usage = usage
        self.runtime = {}
        self.provider_ms = None


def _count(prompt, output, limit):
    if (type(prompt) is not int or type(output) is not int or prompt < 1 or output < 1
            or output > limit or prompt + output > CONTEXT):
        raise ReceiptError("invalid_counters")
    return dict(prompt_tokens=prompt, completion_tokens=output, total_tokens=prompt+output)


def _reply(text, template):
    if type(text) is not str or not 0 < len(text.encode()) <= 65536:
        raise ValueError("empty or oversized reply")
    data = parse_protocol_json(text.encode())
    if (type(data) is not dict or data.keys() != template.keys()
            or any(type(data[k]) is not (int if k == "version" else str)
                   or (v is not None and data[k] != v) for k, v in template.items())):
        raise ValueError("invalid reply schema")


def _result(raw, limit, template):
    result = raw.get("response") if type(raw) is dict else None
    if (type(result) is not dict or raw.get("manifest") != local.q.PIN
            or result.get("model") != local.q.MODEL or type(raw.get("version")) is not str
            or not re.fullmatch(r"\d+\.\d+\.\d+", raw["version"])):
        raise ReceiptError("identity_mismatch")
    msg = result.get("message")
    if type(msg) is not dict or msg.get("role") != "assistant" or result.get("done") is not True:
        raise ReceiptError("unconfirmed_completion")
    if type(raw.get("elapsed_ns")) is not int or not 0 <= raw["elapsed_ns"] < 2**53:
        raise ReceiptError("invalid_timing")
    usage = _count(result.get("prompt_eval_count"), result.get("eval_count"), limit)
    if result.get("done_reason") == "length":
        raise ReceiptError("output_truncated", usage)
    if result.get("done_reason") != "stop":
        raise ReceiptError("unexpected_finish", usage)
    if any(msg.get(k) for k in ("thinking", "function_call", "tool_calls", "refusal")):
        raise ReceiptError("unexpected_action", usage)
    try:
        _reply(msg.get("content"), template)
    except (ValueError, RecursionError):
        raise ReceiptError("invalid_reply", usage) from None
    return msg["content"], usage


class _LocalTurn(OneCompletion):
    """Build the original host-authorized payload, inspect the native receipt before conversion."""

    def __init__(self, goal, system, budget):
        if type(goal) is not str or type(system) is not str or not system.strip():
            raise ReceiptError("invalid_request")
        self.template = parse_protocol_json(goal.encode())["reply"]
        if type(self.template) is not dict or not self.template:
            raise ReceiptError("invalid_request")
        super().__init__(local.LocalQwen(), budget, goal, system)

    async def exchange(self, event):
        if self.calls or event != dict(type="completion_request", model=self.model,
                                       prompt_sha256=self.prompt_sha256):
            raise ReceiptError("unapproved_request")
        self.calls = 1
        start = monotonic_ns()
        try:
            raw = await local._chat(parse_protocol_json(self.body))
        except ValueError as exc:
            category = {"unclean local response": "worker_failed",
                        "unconfirmed local exit": "worker_exit",
                        "unconfirmed local cleanup": "worker_cleanup"}.get(str(exc), "local_transport")
            raise ReceiptError(category) from None
        finally:
            self.duration_ms = (monotonic_ns() - start) // 1_000_000
        self.content, self.usage = _result(raw, self.budget.output_tokens, self.template)
        self.provider.observation = dict(timings_ns=local.timings(raw), ollama_version=raw["version"],
                                         elapsed_ns=raw["elapsed_ns"], done_reason="stop",
                                         response_sha256=sha256(self.content.encode()).hexdigest())
        return dict(id="chatcmpl-aetheros", object="chat.completion", created=1, model=self.model,
                    usage=dict(self.usage), choices=[dict(index=0, finish_reason="stop",
                    message=dict(role="assistant", content=self.content))])


def check_turn(turn, goal, *, output_tokens=MAX_OUTPUT):
    """Check public evidence without contacting the runtime or evaluating generated source."""
    budget = _budget(output_tokens)
    try:
        m, runtime = turn["metrics"], turn["runtime"]
        u, obs = m["usage"], m["local_inference"]
        expected = _count(u["prompt_tokens"], u["completion_tokens"], budget.output_tokens)
        _reply(turn["response"], parse_protocol_json(goal.encode())["reply"])
        valid = (
            turn["prompt_sha256"] == sha256(goal.encode()).hexdigest()
            and obs["response_sha256"] == sha256(turn["response"].encode()).hexdigest()
            and obs["done_reason"] == "stop" and re.fullmatch(r"\d+\.\d+\.\d+", obs["ollama_version"])
            and type(obs["elapsed_ns"]) is int and 0 <= obs["elapsed_ns"] < 2**53
            and u == expected and type(u["total_tokens"]) is int
            and m["usage_source"] == "ollama" and type(m["live_attempts"]) is int
            and m["live_attempts"] == 0 and type(m["provider_attempts"]) is int
            and type(runtime["requests"]) is int
            and all(m[k] is None for k in ("estimated_micro_usd", "price_basis", "billed_cost"))
            and m["provider_attempts"] == runtime["requests"] == 1
            and runtime["termination_confirmed"] is True and runtime["cleanup_confirmed"] is True
            and re.fullmatch("[a-f0-9]{64}", runtime["session_sha256"])
            and type(m["provider_ms"]) is int and m["provider_ms"] >= 0)
    except (KeyError, TypeError, ValueError, RecursionError, AttributeError, ReceiptError):
        valid = False
    if not valid:
        raise ValueError("invalid local receipt")


async def generate(goal, *, system, output_tokens=MAX_OUTPUT):
    """One offline turn, no retries. The caller decides whether to spend a correction turn."""
    budget = _budget(output_tokens)
    evidence, broker = {}, None
    try:
        broker = _LocalTurn(goal, system, budget)
        request = dict(provider="custom", model=broker.model, goal=goal, system_prompt=system,
                       execution_id=str(uuid4()), user_id="proposal", max_iterations=1,
                       max_tokens=budget.output_tokens)
        async with asyncio.timeout(budget.wall_seconds):
            await DockerProposalRuntime(HERMES).run(request, broker, evidence)
        turn = dict(response=broker.content, metrics=broker.metrics(), runtime=evidence,
                    prompt_sha256=broker.prompt_sha256)
        check_turn(turn, goal, output_tokens=output_tokens)
        return turn
    except ReceiptError as exc:
        error = exc
    except (TimeoutError, TimeoutExpired):
        error = ReceiptError("timeout")
    except AdmissionError as exc:
        error = ReceiptError(str(exc) if str(exc) in {"input_budget", "cleanup_unconfirmed",
                             "uncorrelated_result", "isolation_mismatch"} else "runtime_failure")
    except (ValueError, TypeError, KeyError, RecursionError, OSError):
        error = ReceiptError("invalid_request" if broker is None else "invalid_runtime")
    if broker is not None:
        error.provider_ms = broker.duration_ms
        error.usage = error.usage or broker.usage
    error.runtime = evidence
    raise error from None
