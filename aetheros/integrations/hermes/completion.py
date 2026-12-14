"""One approved Chat Completions request. The container cannot supply the body."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import hashlib
import time

from aetheros.ledger.models import canonical_json
from .workspace_client import parse_protocol_json

MODEL = "deepseek-flash"
LIVE_ENDPOINT = "https://api.deepseek.com/chat/completions"
MAX_PROVIDER_BYTES = 128 * 1024


@dataclass(frozen=True, slots=True)
class ProposalBudget:
    """Version 1 admits one attempt, one iteration and at most one completion."""

    wall_seconds: int = 60
    request_bytes: int = 8192
    input_tokens: int = 10000
    output_tokens: int = 1024
    max_estimated_micro_usd: int = 5000

    def __post_init__(self):
        for value, ceiling in (
            (self.wall_seconds, 120), (self.request_bytes, 65536),
            (self.input_tokens, 70000), (self.output_tokens, 4096),
            (self.max_estimated_micro_usd, 50000),
        ):
            if type(value) is not int or not 1 <= value <= ceiling:
                raise ValueError("invalid proposal budget")

    def descriptor(self):
        return {
            "version": 1, "attempts": 1, "iterations": 1, "requests": 1,
            "wall_seconds": self.wall_seconds, "request_bytes": self.request_bytes,
            "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
            "max_estimated_micro_usd": self.max_estimated_micro_usd,
            "response_bytes": MAX_PROVIDER_BYTES,
        }


class AdmissionError(RuntimeError):
    """Only fixed codes are persisted. Never pass remote text to this class."""


def peak_micro_usd(inputs: int, outputs: int) -> int:
    # DeepSeek Flash public peak cache-miss prices on 2026-12-12. Round up.
    return (3 * inputs + 12 * outputs + 9) // 10


@dataclass(frozen=True, slots=True)
class Provider:
    # Trusted-host transport only. Neither the harness nor the child picks it.
    complete: Callable[[bytes], Awaitable[bytes]]
    live: bool = False

    @property
    def route(self):
        return "deepseek-flash-v1" if self.live else "offline-fixture-v1"


class OneCompletion:
    def __init__(self, provider: Provider, budget: ProposalBudget, goal: str, system_prompt: str):
        from . import local_qwen
        self.local = type(provider) is local_qwen.LocalQwen
        if provider.route == local_qwen.q.ROUTE and not self.local:
            raise AdmissionError("route_mismatch")
        self.model = local_qwen.q.MODEL if self.local else MODEL
        self.provider = provider
        self.budget = budget
        self.prompt_sha256 = hashlib.sha256(goal.encode()).hexdigest()
        messages = [{"role": "system", "content": system_prompt},
                    {"role": "user", "content": goal}]
        self.body = canonical_json(local_qwen.payload(messages, budget.output_tokens) if self.local else {
            "model": MODEL, "messages": messages,
            "stream": False, "thinking": {"type": "disabled"},
            "response_format": {"type": "json_object"},
            "max_tokens": budget.output_tokens,
        }).encode()
        # Bytes plus framing is a conservative local admission heuristic, not
        # the provider's tokenizer or an enforceable account spending limit.
        if len(self.body) > budget.request_bytes or len(self.body) + 256 > budget.input_tokens:
            raise AdmissionError("input_budget")
        if provider.live and peak_micro_usd(
            budget.input_tokens, budget.output_tokens
        ) > budget.max_estimated_micro_usd:
            raise AdmissionError("price_budget")
        self.calls = 0
        self.duration_ms = None
        self.usage = None
        self.estimated_micro_usd = None
        self.content = None

    async def exchange(self, event: dict) -> dict:
        if self.calls or event != {
            "type": "completion_request", "model": self.model, "prompt_sha256": self.prompt_sha256,
        }:
            raise AdmissionError("unapproved_request")
        self.calls = 1  # consume before awaiting, even on cancellation or bad JSON
        start = time.monotonic()
        try:
            raw = await self.provider.complete(self.body)
        except Exception:
            raise AdmissionError("provider_failure") from None
        finally:
            self.duration_ms = int((time.monotonic() - start) * 1000)
        if type(raw) is not bytes or len(raw) > MAX_PROVIDER_BYTES:
            raise AdmissionError("provider_response_limit")
        try:
            data = parse_protocol_json(raw)
            if data["model"] != self.model:
                raise AdmissionError("model_mismatch")
            usage = data.get("usage")
            if usage is not None:
                numbers = {key: usage[key] for key in
                           ("prompt_tokens", "completion_tokens", "total_tokens")}
                inputs, outputs, total = numbers.values()
                if (any(type(n) is not int or not 0 < n < 2**31 for n in numbers.values())
                        or inputs + outputs != total):
                    raise AdmissionError("invalid_usage")
                self.usage = numbers
                if self.provider.live:
                    self.estimated_micro_usd = peak_micro_usd(inputs, outputs)
                if inputs > self.budget.input_tokens or outputs > self.budget.output_tokens:
                    raise AdmissionError("token_budget")
            elif self.provider.live or self.local:
                raise AdmissionError("missing_usage")
            choices = data["choices"]
            if type(choices) is not list or len(choices) != 1:
                raise AdmissionError("multiple_choices")
            choice = choices[0]
            msg = choice["message"]
            content = msg["content"]
            if (
                choice["finish_reason"] != "stop" or msg["role"] != "assistant"
                or msg.get("tool_calls") or msg.get("function_call") or msg.get("refusal")
                or type(content) is not str or not 0 < len(content.encode()) <= 65536
            ):
                raise AdmissionError("invalid_completion")
            self.content = content
        except (KeyError, TypeError, ValueError, RecursionError):
            raise AdmissionError("provider_protocol") from None
        # No remote metadata, function calls or auxiliary fields reach Hermes.
        return {
            "id": "chatcmpl-aetheros", "object": "chat.completion", "created": 1,
            "model": self.model, "usage": dict(self.usage) if self.usage else None,
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": content}}],
        }

    def metrics(self):
        return {
            "provider_attempts": self.calls,
            "live_attempts": self.calls if self.provider.live else 0,
            "provider_ms": self.duration_ms, "usage": dict(self.usage) if self.usage else None,
            "usage_source": ("unavailable" if self.usage is None else
                             "ollama" if self.local else "provider" if self.provider.live else "fixture"),
            **({"local_inference": self.provider.observation} if self.local else {}),
            "estimated_micro_usd": self.estimated_micro_usd,
            "price_basis": "deepseek-flash-peak-2026-12-12" if self.provider.live else None,
            "billed_cost": None,
        }
