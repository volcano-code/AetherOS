"""Host-owned, action-bound dispatch over the durable Effect Coordinator.

This is an internal API for a trusted host, not an authentication service. The
host resolves identity and reviews capability pins before constructing a scope;
model arguments and tool results cannot supply that authority. Every invocation
requires an explicit decision receipt and a durable, one-use permit.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import StrEnum
import hashlib
import json
import re
from typing import Any
from uuid import uuid4

from aetheros.ledger import EventAppend, SQLiteEventStore
from aetheros.ledger.models import canonical_json, freeze_json, utc_timestamp
from aetheros.security.approval import ApprovalRequest, ApprovalStatus

from .coordinator import EffectCoordinator
from .models import EffectStatus

MAX_ARGUMENT_BYTES = 64 * 1024
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")


class DispatchDenied(RuntimeError):
    """No handler was authorized by this dispatch request."""


class DispatchOutcomeUnknown(RuntimeError):
    """Dispatch started but a terminal effect outcome could not be confirmed."""


class Outcome(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNKNOWN = "unknown"


def _identifier(value: str, name: str) -> None:
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError(f"{name} must be a non-empty string of at most 256 characters")
    if any(ord(char) < 32 for char in value):
        raise ValueError(f"{name} must not contain control characters")


def _digest(value: str, name: str) -> None:
    if not isinstance(value, str) or _DIGEST.fullmatch(value) is None:
        raise ValueError(f"{name} must be a lowercase SHA-256 hex digest")


def content_digest(value: Any) -> str:
    """Digest the project's deterministic JSON profile; never stringify objects."""
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class DispatchScope:
    principal_id: str
    approver_id: str
    task_id: str
    execution_id: str
    hermes_session_id: str
    profile_id: str
    harness_digest: str
    origin: str

    def __post_init__(self) -> None:
        for name, value in asdict(self).items():
            _identifier(value, name)
        _digest(self.harness_digest, "harness_digest")


@dataclass(frozen=True, slots=True)
class ToolIdentity:
    name: str
    schema_digest: str
    capability_digest: str

    def __post_init__(self) -> None:
        _identifier(self.name, "tool name")
        _digest(self.schema_digest, "schema_digest")
        _digest(self.capability_digest, "capability_digest")


@dataclass(frozen=True, slots=True)
class PreparedDispatch:
    effect_id: str
    scope: DispatchScope
    tool: ToolIdentity
    arguments: Mapping[str, Any]
    expires_at: datetime
    admission_digest: str | None = None

    def __post_init__(self) -> None:
        _identifier(self.effect_id, "effect_id")
        if not isinstance(self.scope, DispatchScope) or not isinstance(self.tool, ToolIdentity):
            raise TypeError("dispatch requires a typed host scope and tool identity")
        if not isinstance(self.arguments, Mapping):
            raise TypeError("tool arguments must be an object")
        encoded = canonical_json(self.arguments)
        if len(encoded.encode("utf-8")) > MAX_ARGUMENT_BYTES:
            raise ValueError("tool arguments exceed the 64 KiB dispatch limit")
        # Validate non-finite values before freezing; make caller mutation harmless.
        object.__setattr__(self, "arguments", freeze_json(json.loads(encoded)))
        if not isinstance(self.expires_at, datetime):
            raise TypeError("expires_at must be a timezone-aware datetime")
        utc_timestamp(self.expires_at)
        object.__setattr__(self, "expires_at", self.expires_at.astimezone(timezone.utc))
        if self.admission_digest is not None:
            _digest(self.admission_digest, "admission_digest")

    @property
    def stream_id(self) -> str:
        # Each effect has its own CAS stream; unrelated task events cannot prevent
        # a successful handler from recording its settlement.
        return f"effect:{self.effect_id}"

    @property
    def action_digest(self) -> str:
        payload = {
            "version": "aetheros.dispatch.v2" if self.admission_digest is not None
            else "aetheros.dispatch.v1",
            "effect_id": self.effect_id,
            "stream_id": self.stream_id,
            "scope": asdict(self.scope),
            "tool": asdict(self.tool),
            "arguments": self.arguments,
            "expires_at": utc_timestamp(self.expires_at),
        }
        if self.admission_digest is not None:
            payload["admission_digest"] = self.admission_digest
        return "sha256:" + content_digest(payload)

    def copy_arguments(self) -> dict[str, Any]:
        return json.loads(canonical_json(self.arguments))


@dataclass(frozen=True, slots=True)
class DispatchPermit:
    effect_id: str
    action_digest: str
    permit_id: str


class DispatchGateway:
    """Consume authority durably before invoking one trusted, synchronous handler.

    A result classifier belongs to the reviewed tool adapter, never to the model.
    It may declare FAILED only with evidence of a definite failure. Generic error
    strings, timeouts and transport errors must classify as UNKNOWN. This class
    neither retries calls nor claims provider-level exactly-once execution.

    Admission guards gate new execution; ownership guards also protect its
    settlement. Revoking admission after consumption must not erase a result
    or prevent an ownership-valid UNKNOWN record.
    """

    def __init__(
        self,
        store: SQLiteEventStore,
        scope: DispatchScope,
        *,
        clock: Callable[[], datetime] | None = None,
        guard: Callable[[], Mapping[str, str]] | None = None,
        admission_digest: str | None = None,
        admission_guard: Callable[[], Mapping[str, str]] | None = None,
    ) -> None:
        if not isinstance(scope, DispatchScope):
            raise TypeError("scope must be supplied by the trusted host")
        self.effects = EffectCoordinator(store)
        self.scope = scope
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._guard = guard
        if (admission_digest is None) != (admission_guard is None):
            raise ValueError("durable admission requires both an exact binding and a guard")
        if admission_digest is not None:
            _digest(admission_digest, "admission_digest")
            if not callable(admission_guard):
                raise TypeError("admission guard must be a trusted host callable")
        self._admission_digest = admission_digest
        self._admission_guard = admission_guard

    def with_admission(self, binding_digest: str, guard: Callable[[], Mapping[str, str]]):
        """Bind a new gateway without mutating an existing host/tool binding."""
        if self._admission_digest is not None:
            raise ValueError("gateway already has an admission binding")
        return DispatchGateway(
            self.effects.store, self.scope, clock=self._clock, guard=self._guard,
            admission_digest=binding_digest, admission_guard=guard,
        )

    @staticmethod
    def _validated_heads(heads: Mapping[str, str]) -> dict[str, str]:
        if not isinstance(heads, Mapping) or not heads:
            raise DispatchDenied("host guard must bind a durable snapshot")
        heads = dict(heads)
        if any(
            not isinstance(stream, str) or not stream.strip()
            or not isinstance(digest, str) or _DIGEST.fullmatch(digest) is None
            for stream, digest in heads.items()
        ):
            raise DispatchDenied("host guard returned invalid stream heads")
        return heads

    def _guard_heads(self) -> Mapping[str, str] | None:
        if self._guard is None:
            return None
        return self._validated_heads(self._guard())

    def _admission_heads(self) -> Mapping[str, str] | None:
        if self._admission_guard is None:
            return None
        return self._validated_heads(self._admission_guard())

    def _authority_heads(self) -> Mapping[str, str] | None:
        ownership = self._guard_heads()
        admission = self._admission_heads()
        if admission is None:
            return ownership
        heads = dict(ownership or {})
        for stream, digest in admission.items():
            if stream in heads and heads[stream] != digest:
                raise DispatchDenied("host and admission guards disagree")
            heads[stream] = digest
        return heads

    def _validate(self, action: PreparedDispatch) -> None:
        if action.scope != self.scope:
            raise DispatchDenied("dispatch scope does not match the host identity")
        if action.admission_digest != self._admission_digest:
            raise DispatchDenied("dispatch does not match the gateway's admission binding")
        now = self._clock()
        utc_timestamp(now)
        if now >= action.expires_at:
            raise DispatchDenied("dispatch approval window expired")

    def prepare(
        self,
        tool: ToolIdentity,
        arguments: Mapping[str, Any],
        *,
        expires_at: datetime,
        effect_id: str | None = None,
    ) -> PreparedDispatch:
        action = PreparedDispatch(
            effect_id or str(uuid4()), self.scope, tool, arguments, expires_at,
            self._admission_digest,
        )
        self._validate(action)
        self.effects.record_intent(
            stream_id=action.stream_id,
            effect_id=action.effect_id,
            action_digest=action.action_digest,
            actor_id=self.scope.principal_id,
            context={
                **asdict(self.scope),
                "tool_name": tool.name,
                "schema_digest": tool.schema_digest,
                "capability_digest": tool.capability_digest,
                "expires_at": utc_timestamp(action.expires_at),
                **({"admission_digest": action.admission_digest}
                   if action.admission_digest is not None else {}),
            },
            expected_heads=self._admission_heads(),
        )
        return action

    def intent_event(self, action: PreparedDispatch) -> EventAppend:
        """Build an intent for an atomic host workflow without writing it.

        The caller must submit this event with a GENESIS_HASH precondition on
        the effect stream and, for durable admission, the current heads from
        its matching admission snapshot. This builder does not commit those
        guards. It grants no permit and invokes no handler.
        """
        self._validate(action)
        return EventAppend(
            stream_id=action.stream_id,
            event_type="effect.intent_recorded",
            actor_id=self.scope.principal_id,
            event_id=f"effect-intent:{action.stream_id}:{action.effect_id}",
            payload={
                "effect_id": action.effect_id,
                "action_digest": action.action_digest,
                "idempotency_key": None,
                "context": {
                    **asdict(self.scope),
                    "tool_name": action.tool.name,
                    "schema_digest": action.tool.schema_digest,
                    "capability_digest": action.tool.capability_digest,
                    "expires_at": utc_timestamp(action.expires_at),
                    **({"admission_digest": action.admission_digest}
                       if action.admission_digest is not None else {}),
                },
            },
        )

    def validate_approval(self, action: PreparedDispatch, approval: ApprovalRequest) -> None:
        """Check a host receipt without issuing authority or changing the ledger."""
        self._validate(action)
        if (
            approval.status is not ApprovalStatus.APPROVED
            or approval.user_id != self.scope.approver_id
            or approval.decided_by != self.scope.approver_id
            or approval.action_digest != action.action_digest
        ):
            raise DispatchDenied("approval must bind the host approver to this exact action")

    def issue_permit(self, action: PreparedDispatch, approval: ApprovalRequest) -> DispatchPermit:
        self.validate_approval(action, approval)
        permit = DispatchPermit(action.effect_id, action.action_digest, str(uuid4()))
        self.effects.issue_permit(
            stream_id=action.stream_id,
            effect_id=action.effect_id,
            action_digest=permit.action_digest,
            permit_id=permit.permit_id,
            approval=approval,
            expected_heads=self._authority_heads(),
        )
        return permit

    def dispatch(
        self,
        action: PreparedDispatch,
        permit: DispatchPermit,
        invoke: Callable[[dict[str, Any]], Any],
        *,
        classify_result: Callable[[Any], Outcome],
    ) -> Any:
        self._validate(action)
        if (
            not isinstance(permit, DispatchPermit)
            or permit.effect_id != action.effect_id
            or permit.action_digest != action.action_digest
        ):
            raise DispatchDenied("permit does not match the exact prepared action")
        # No handler is called if the durable CAS fails, including a competing
        # process consuming this permit. Do not retry the entire operation.
        self.effects.begin_dispatch(
            stream_id=action.stream_id,
            effect_id=action.effect_id,
            action_digest=action.action_digest,
            permit_id=permit.permit_id,
            dispatcher_id=self.scope.principal_id,
            expected_heads=self._authority_heads(),
        )
        try:
            # Recheck after potentially waiting for SQLite. An expired consumed
            # permit stays non-replayable, even though no handler was called.
            self._validate(action)
            self._guard_heads()
            self._admission_heads()
            result = invoke(action.copy_arguments())
            outcome = classify_result(result)
            if not isinstance(outcome, Outcome) or outcome is Outcome.UNKNOWN:
                raise DispatchOutcomeUnknown("handler did not confirm a terminal outcome")
            result_digest = "sha256:" + content_digest(result)
            self.effects.settle(
                stream_id=action.stream_id,
                effect_id=action.effect_id,
                outcome=outcome.value,
                actor_id=self.scope.principal_id,
                result_digest=result_digest,
                expected_heads=self._guard_heads(),
            )
            return result
        except BaseException as exc:
            # Includes cancellation/interrupts and settlement failure after the
            # effect may have happened. If storage is unavailable, the durable
            # dispatch_started marker still prevents reuse after restart.
            try:
                snapshot = self.effects.get(action.stream_id, action.effect_id)
                if snapshot is not None and snapshot.status is EffectStatus.DISPATCH_STARTED:
                    self.effects.mark_unknown(
                        stream_id=action.stream_id,
                        effect_id=action.effect_id,
                        actor_id=self.scope.principal_id,
                        reason_code="handler_or_settlement_unconfirmed",
                        expected_heads=self._guard_heads(),
                    )
            except Exception:
                pass
            if not isinstance(exc, Exception):
                raise
            # Do not pass arbitrary tool exception text (possibly secrets) into
            # Hermes' error logger, the ledger, or the model-visible response.
            raise DispatchOutcomeUnknown(
                "dispatch outcome is unconfirmed; reconcile before any new attempt"
            ) from None
