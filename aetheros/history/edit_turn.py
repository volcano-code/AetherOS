"""Longer edit budget for the R4-08 agent, using the unmodified local Qwen transport."""

import asyncio
from hashlib import sha256
import re
from subprocess import TimeoutExpired
from uuid import uuid4

from aetheros.integrations.hermes.completion import AdmissionError, ProposalBudget
from aetheros.integrations.hermes.proposal_runtime import DockerProposalRuntime
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from .proposal import HERMES
from .receipt_v2 import CONTEXT, ReceiptError, _LocalTurn, _count, _reply

OUTPUT = 384
BUDGET = ProposalBudget(wall_seconds=120, input_tokens=CONTEXT,
                        request_bytes=CONTEXT - OUTPUT - 256, output_tokens=OUTPUT)


def check_turn(turn, goal):
    """Check public evidence without contacting the runtime or evaluating generated source."""
    budget = BUDGET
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


async def generate(goal, *, system):
    """One offline turn, no retries. The caller decides whether to spend a correction turn."""
    budget = BUDGET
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
        check_turn(turn, goal)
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
