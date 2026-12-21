"""Strict OpenAI smoke request and shared, single-use OpenAI turn settlement."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
import hashlib
import time
from uuid import uuid4

from aetheros.effects.gateway import content_digest
from aetheros.integrations.hermes.completion import AdmissionError, OneCompletion, ProposalBudget
from aetheros.integrations.hermes.proposal_runtime import LOCK, bridge_digest
from aetheros.integrations.hermes.source import EXPECTED_HERMES_SHA
from aetheros.ledger.models import canonical_json
from .model_proposal import ProposalContext, ProposalRejected
from .proposal_run import ProposalResult, _reserve
from .proposal_store import CandidateStoreError


@dataclass(frozen=True, slots=True)
class OpenAIProvider:
    complete: Callable[[bytes], Awaitable[bytes]] = field(repr=False)
    endpoint = "https://api.openai.com/v1/chat/completions"
    route = "openai-gpt-5.4-nano-v1"
    live = True


def micro_usd(inputs: int, outputs: int) -> int:
    # GPT-5.4 nano standard, uncached USD per million tokens: $0.20 / $1.25.
    return (20 * inputs + 125 * outputs + 99) // 100


def proposal_format(context: ProposalContext) -> dict:
    """Constrain generation to the exact reply shape still verified by context.parse."""
    fields = {
        "version": {"type": "integer", "enum": [1]},
        "context_digest": {"type": "string", "enum": [context.digest]},
        "path": {"type": "string", "enum": [context.path]},
        "replacement": {"type": "string", "description": "Complete corrected Python source."},
        "explanation": {"type": "string", "description": "One short line explaining the fix."},
    }
    return {"type": "json_schema", "json_schema": {
        "name": "aetheros_proposal_v1", "strict": True,
        "schema": {"type": "object", "properties": fields, "required": list(fields),
                   "additionalProperties": False},
    }}


class OpenAICompletion(OneCompletion):
    """Reuse the locked single-use exchange and response checks with OpenAI pricing."""

    model = "gpt-5.4-nano-2026-03-17"
    # Hermes rewrites GPT-5 system messages to developer. The pinned, offline
    # bridge accepts system/user. Only the host selects the actual wire model.
    bridge_model = "aetheros-openai-smoke-v1"
    local = False

    def __init__(self, provider: OpenAIProvider, budget: ProposalBudget,
                 context: ProposalContext, system_prompt: str):
        goal = context.prompt()
        self.provider = provider
        self.budget = budget
        self.prompt_sha256 = hashlib.sha256(goal.encode()).hexdigest()
        self.body = canonical_json({
            "model": self.model, "stream": False, "store": False,
            "messages": [{"role": "system", "content": system_prompt},
                         {"role": "user", "content": goal}],
            "response_format": proposal_format(context),
            "max_completion_tokens": budget.output_tokens,
        }).encode()
        if len(self.body) > budget.request_bytes or len(self.body) + 256 > budget.input_tokens:
            raise AdmissionError("input_budget")
        if micro_usd(budget.input_tokens, budget.output_tokens) > budget.max_estimated_micro_usd:
            raise AdmissionError("price_budget")
        self.calls = 0
        self.content = self.usage = self.duration_ms = self.estimated_micro_usd = None

    async def exchange(self, event):
        if type(event) is not dict or event.get("model") != self.bridge_model:
            raise AdmissionError("unapproved_request")
        try:
            reply = await super().exchange({**event, "model": self.model})
            return {**reply, "model": self.bridge_model}
        finally:
            # The v1 exchange assigns its legacy estimate even on token overrun.
            if self.usage:
                self.estimated_micro_usd = micro_usd(
                    self.usage["prompt_tokens"], self.usage["completion_tokens"],
                )

    def metrics(self):
        return {**super().metrics(), "price_basis": "openai-gpt-5.4-nano-standard-2026-12-21"}


async def propose_openai(store, context, *, harness, runtime, provider, budget):
    """Reserve before transport. No retries, edit dispatch, or storage of response text."""
    if type(provider) is not OpenAIProvider or harness.model_route != provider.route:
        raise AdmissionError("route_mismatch")
    broker = OpenAICompletion(provider, budget, context, harness.system_prompt)
    return await _execute_turn(store, context, harness, runtime, provider, broker,
                               budget, budget.descriptor())


async def _execute_turn(store, context, harness, runtime, provider, broker, budget,
                        limits, candidates=None):
    """Reserve a whole turn before model access. Persist only validated candidate data."""
    goal = context.prompt()
    descriptor = {
        "version": 1, "execution_id": str(uuid4()), "context_digest": context.digest,
        "harness_digest": harness.digest, "budget": limits, "route": provider.route,
        "mode": "live" if provider.live else "offline",
        "endpoint": provider.endpoint, "model": broker.model, "bridge_model": broker.bridge_model,
        "image_id": runtime.image_id,
        "hermes_commit": EXPECTED_HERMES_SHA, "lock_sha256": LOCK, "bridge_sha256": bridge_digest(),
        "request_sha256": hashlib.sha256(broker.body).hexdigest(), "request_bytes": len(broker.body),
    }
    reservation, origin, issue_head = _reserve(
        store, context, harness, descriptor, {}, candidates, None,
    )
    request = {
        "provider": "custom", "model": broker.bridge_model, "goal": goal,
        "system_prompt": harness.system_prompt,
        "execution_id": descriptor["execution_id"], "user_id": "proposal", "max_iterations": 1,
        "max_tokens": budget.output_tokens,
    }
    evidence = {}
    start = time.monotonic()
    status, reason = "unknown", "runtime_failure"
    candidate = artifact = None
    try:
        async with asyncio.timeout(budget.wall_seconds):
            await runtime.run(request, broker, evidence)
        if (broker.calls != 1 or broker.content is None or evidence.get("requests") != 1
                or not evidence.get("termination_confirmed") or not evidence.get("cleanup_confirmed")):
            raise AdmissionError("unconfirmed_turn")
        if getattr(broker, "stop", None):
            raise ProposalRejected(broker.stop)
        parsed = context.parse(broker.content)
        if candidates is not None:
            artifact = candidates.save(reservation, origin, issue_head, parsed)
        candidate = parsed
        status, reason = "accepted", "valid_candidate"
    except CandidateStoreError:
        reason = "candidate_store_failure"
    except ProposalRejected as exc:
        status, reason = "rejected", exc.code
    except AdmissionError as exc:
        reason = str(exc)
    except TimeoutError:
        reason = "deadline"
    except asyncio.CancelledError:
        reason = "cancelled"
        raise
    except Exception:
        # Only persist fixed codes. Transport errors can contain private information.
        reason = "runtime_failure"
    finally:
        report = {
            **descriptor, **broker.metrics(), "runtime": evidence, "status": status, "reason": reason,
            "elapsed_ms": int((time.monotonic() - start) * 1000),
            "candidate_digest": content_digest(candidate.to_dict()) if candidate else None,
            **({"candidate_artifact_digest": artifact} if candidates is not None else {}),
            "response_sha256": hashlib.sha256(broker.content.encode()).hexdigest() if broker.content else None,
        }
        store.append(stream_id=reservation.stream_id, event_type="model.proposal_settled",
                     actor_id="proposal-host", payload=report, expected_previous_hash=reservation.event_hash)
    return ProposalResult(report, candidate if candidates is not None else None)
