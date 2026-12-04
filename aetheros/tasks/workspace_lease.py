"""Durable workspace worker ownership without authorizing effect replay.

A lease is host liveness evidence, not proof that a child has stopped. Expiry
never transfers ownership. The host must separately fence an old worker before
recording revocation; only a different effect can subsequently acquire a lease.
Event plans let the host commit an acquisition with its task claim atomically.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from enum import StrEnum
import math
import re
from types import MappingProxyType
from uuid import UUID

from aetheros.ledger import EventAppend, GENESIS_HASH, SQLiteEventStore
from aetheros.ledger.models import utc_timestamp

MIN_LEASE_SECONDS = 1.0
MAX_LEASE_SECONDS = 300.0
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")


class WorkspaceLeaseError(RuntimeError):
    """A stale, expired, conflicting or malformed worker lease was rejected."""


class LeaseStatus(StrEnum):
    ACTIVE = "active"
    RELEASED = "released"
    UNKNOWN = "unknown"
    REVOKED = "revoked"


def _identifier(value: str, label: str) -> None:
    if (
        type(value) is not str or not value.strip() or len(value) > 256
        or any(ord(character) < 32 for character in value)
    ):
        raise ValueError(f"{label} must be a bounded non-empty identifier")


def _digest(value: str, label: str) -> None:
    if type(value) is not str or _DIGEST.fullmatch(value) is None:
        raise ValueError(f"{label} must be a lowercase SHA-256 digest")


def _owner(value: str) -> None:
    try:
        valid = type(value) is str and str(UUID(value)) == value
    except (ValueError, TypeError, AttributeError):
        valid = False
    if not valid:
        raise ValueError("owner_id must be a canonical UUID")


def _time(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("lease timestamps must be timezone-aware datetimes")
    return value.astimezone(timezone.utc)


def _parse_time(value: str) -> datetime:
    if type(value) is not str:
        raise ValueError("lease timestamp must be a string")
    parsed = _time(datetime.fromisoformat(value))
    if utc_timestamp(parsed) != value:
        raise ValueError("lease timestamps must use canonical UTC encoding")
    return parsed


def _ttl(value: float) -> float:
    if (
        isinstance(value, bool) or not isinstance(value, (int, float))
        or not MIN_LEASE_SECONDS <= value <= MAX_LEASE_SECONDS or not math.isfinite(value)
    ):
        raise ValueError("lease TTL must be finite and between 1 and 300 seconds")
    return float(value)


@dataclass(frozen=True, slots=True)
class LeaseScope:
    task_id: str
    execution_id: str
    effect_id: str
    action_digest: str
    workspace_digest: str

    def __post_init__(self) -> None:
        for name in ("task_id", "execution_id", "effect_id"):
            _identifier(getattr(self, name), name)
        _digest(self.workspace_digest, "workspace_digest")
        if type(self.action_digest) is not str or not self.action_digest.startswith("sha256:"):
            raise ValueError("action_digest must be a sha256-prefixed digest")
        _digest(self.action_digest[7:], "action_digest")


@dataclass(frozen=True, slots=True)
class WorkspaceLease:
    scope: LeaseScope
    owner_id: str
    epoch: int
    status: LeaseStatus
    acquired_at: datetime
    heartbeat_at: datetime
    expires_at: datetime
    updated_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.scope, LeaseScope):
            raise TypeError("lease scope must be typed")
        _owner(self.owner_id)
        if type(self.epoch) is not int or self.epoch < 1:
            raise ValueError("lease epoch must be a positive integer")
        if not isinstance(self.status, LeaseStatus):
            raise TypeError("lease status must be typed")
        for name in ("acquired_at", "heartbeat_at", "expires_at", "updated_at"):
            object.__setattr__(self, name, _time(getattr(self, name)))
        if not self.acquired_at <= self.heartbeat_at <= self.updated_at:
            raise ValueError("lease timestamps run backwards")
        if not MIN_LEASE_SECONDS <= (self.expires_at - self.heartbeat_at).total_seconds() <= MAX_LEASE_SECONDS:
            raise ValueError("lease heartbeat deadline has an invalid TTL")

    @property
    def stream_id(self) -> str:
        return WorkspaceLeaseCoordinator.stream_id(self.scope.workspace_digest)

    def same_owner(self, other: WorkspaceLease) -> bool:
        return (
            isinstance(other, WorkspaceLease) and self.scope == other.scope
            and self.owner_id == other.owner_id and self.epoch == other.epoch
        )


@dataclass(frozen=True, slots=True)
class LeasePlan:
    event: EventAppend
    expected_heads: Mapping[str, str]
    lease: WorkspaceLease

    def __post_init__(self) -> None:
        object.__setattr__(self, "expected_heads", MappingProxyType(dict(self.expected_heads)))


_PAYLOAD_FIELDS = {
    "version", "scope", "owner_id", "epoch", "status", "acquired_at", "heartbeat_at",
    "expires_at", "updated_at", "reason_code", "fence_evidence_digest",
}
_EVENT_STATUS = {
    "workspace.lease_acquired": LeaseStatus.ACTIVE,
    "workspace.lease_heartbeat": LeaseStatus.ACTIVE,
    "workspace.lease_released": LeaseStatus.RELEASED,
    "workspace.lease_unknown": LeaseStatus.UNKNOWN,
    "workspace.lease_revoked": LeaseStatus.REVOKED,
}


def _payload(lease: WorkspaceLease, reason_code=None, fence_evidence_digest=None) -> dict:
    return {
        "version": 1, "scope": asdict(lease.scope), "owner_id": lease.owner_id,
        "epoch": lease.epoch, "status": lease.status.value,
        "acquired_at": utc_timestamp(lease.acquired_at),
        "heartbeat_at": utc_timestamp(lease.heartbeat_at),
        "expires_at": utc_timestamp(lease.expires_at),
        "updated_at": utc_timestamp(lease.updated_at),
        "reason_code": reason_code, "fence_evidence_digest": fence_evidence_digest,
    }


def _decode(payload) -> WorkspaceLease:
    if not isinstance(payload, Mapping) or set(payload) != _PAYLOAD_FIELDS:
        raise ValueError("invalid lease payload shape")
    if type(payload["version"]) is not int or payload["version"] != 1:
        raise ValueError("unsupported lease payload version")
    return WorkspaceLease(
        LeaseScope(**payload["scope"]), payload["owner_id"], payload["epoch"],
        LeaseStatus(payload["status"]), _parse_time(payload["acquired_at"]),
        _parse_time(payload["heartbeat_at"]), _parse_time(payload["expires_at"]),
        _parse_time(payload["updated_at"]),
    )


class WorkspaceLeaseCoordinator:
    """CAS plans for a workspace's monotonic owner epochs.

    All observations use a host clock. A plan is not a live authorization token:
    the host must recheck ownership before dispatch and enforce an independent
    filesystem/process fence at the actual write boundary. Clock expiry alone
    never proves process termination or safe recovery.
    """

    def __init__(self, store: SQLiteEventStore, *, clock: Callable[[], datetime] | None = None):
        self.store = store
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    @staticmethod
    def stream_id(workspace_digest: str) -> str:
        _digest(workspace_digest, "workspace_digest")
        return "workspace-lease:" + workspace_digest

    def _read(self, workspace_digest):
        events = self.store.verify_stream(self.stream_id(workspace_digest))
        current = None
        used_effects = set()
        try:
            for event in events:
                next_lease = _decode(event.payload)
                if next_lease.scope.workspace_digest != workspace_digest:
                    raise ValueError("lease belongs to another workspace")
                if _EVENT_STATUS.get(event.event_type) is not next_lease.status:
                    raise ValueError("invalid lease event/status")
                reason = event.payload["reason_code"]
                evidence = event.payload["fence_evidence_digest"]
                if event.event_type == "workspace.lease_acquired":
                    if reason is not None or evidence is not None:
                        raise ValueError("acquisition has terminal metadata")
                    if current is not None and current.status not in {LeaseStatus.RELEASED, LeaseStatus.REVOKED}:
                        raise ValueError("an unfenced lease cannot be replaced")
                    if next_lease.epoch != (1 if current is None else current.epoch + 1):
                        raise ValueError("lease epoch is not monotonic")
                    if next_lease.scope.effect_id in used_effects:
                        raise ValueError("an effect cannot reacquire execution ownership")
                    if next_lease.acquired_at != next_lease.heartbeat_at or next_lease.heartbeat_at != next_lease.updated_at:
                        raise ValueError("invalid acquisition timestamps")
                    if current is not None and next_lease.acquired_at < current.updated_at:
                        raise ValueError("lease acquisition clock moved backwards")
                    used_effects.add(next_lease.scope.effect_id)
                else:
                    if current is None or not current.same_owner(next_lease):
                        raise ValueError("lease identity changed within an epoch")
                    if next_lease.updated_at < current.updated_at or next_lease.acquired_at != current.acquired_at:
                        raise ValueError("lease observation time moved backwards")
                    if event.event_type == "workspace.lease_heartbeat":
                        if current.status is not LeaseStatus.ACTIVE or next_lease.updated_at >= current.expires_at:
                            raise ValueError("expired or inactive lease cannot be renewed")
                        if reason is not None or evidence is not None or next_lease.heartbeat_at != next_lease.updated_at:
                            raise ValueError("invalid heartbeat metadata")
                        if next_lease.expires_at <= current.expires_at:
                            raise ValueError("heartbeat must extend the deadline")
                    else:
                        allowed = {LeaseStatus.ACTIVE, LeaseStatus.UNKNOWN} if next_lease.status is LeaseStatus.REVOKED else {LeaseStatus.ACTIVE}
                        if current.status not in allowed:
                            raise ValueError("invalid terminal lease transition")
                        if next_lease.heartbeat_at != current.heartbeat_at or next_lease.expires_at != current.expires_at:
                            raise ValueError("terminal transition changed heartbeat/deadline")
                        _identifier(reason, "reason_code")
                        if next_lease.status in {LeaseStatus.RELEASED, LeaseStatus.REVOKED}:
                            _digest(evidence, "fence_evidence_digest")
                        elif evidence is not None:
                            raise ValueError("unexpected fence evidence")
                        if (
                            next_lease.status is LeaseStatus.REVOKED
                            and current.status is LeaseStatus.ACTIVE
                            and next_lease.updated_at < current.expires_at
                        ):
                            raise ValueError("live active lease cannot be revoked for recovery")
                _identifier(event.actor_id, "actor_id")
                if event.event_type != "workspace.lease_revoked" and event.actor_id != next_lease.owner_id:
                    raise ValueError("lease event actor does not match owner")
                current = next_lease
        except (TypeError, ValueError, KeyError, AttributeError) as exc:
            raise WorkspaceLeaseError("invalid durable lease event sequence") from exc
        head = events[-1].event_hash if events else GENESIS_HASH
        return current, head, used_effects

    def snapshot(self, workspace_digest: str) -> tuple[WorkspaceLease | None, str]:
        lease, head, _ = self._read(workspace_digest)
        return lease, head

    def read(self, workspace_digest: str) -> WorkspaceLease | None:
        return self.snapshot(workspace_digest)[0]

    def _current(self, lease: WorkspaceLease, *, active=False):
        if not isinstance(lease, WorkspaceLease):
            raise TypeError("a typed lease identity is required")
        current, head, _ = self._read(lease.scope.workspace_digest)
        if current is None or not current.same_owner(lease):
            raise WorkspaceLeaseError("lease ownership or execution scope changed")
        now = _time(self._clock())
        if now < current.updated_at:
            raise WorkspaceLeaseError("host lease clock moved backwards")
        if active and (current.status is not LeaseStatus.ACTIVE or now >= current.expires_at):
            raise WorkspaceLeaseError("lease is inactive or expired")
        return current, head, now

    def require_active(self, lease: WorkspaceLease) -> tuple[WorkspaceLease, str]:
        current, head, _ = self._current(lease, active=True)
        return current, head

    @staticmethod
    def _plan(lease, head, event_type, *, reason_code=None, fence_evidence_digest=None, actor_id=None):
        return LeasePlan(
            EventAppend(lease.stream_id, event_type, actor_id or lease.owner_id,
                        _payload(lease, reason_code, fence_evidence_digest)),
            {lease.stream_id: head}, lease,
        )

    def plan_acquire(self, scope: LeaseScope, *, owner_id: str, ttl_seconds: float = 30) -> LeasePlan:
        if not isinstance(scope, LeaseScope):
            raise TypeError("a typed lease scope is required")
        _owner(owner_id)
        ttl = _ttl(ttl_seconds)
        current, head, used_effects = self._read(scope.workspace_digest)
        if current is not None and current.status not in {LeaseStatus.RELEASED, LeaseStatus.REVOKED}:
            raise WorkspaceLeaseError("current owner must release or be fenced; expiry is not takeover")
        if scope.effect_id in used_effects:
            raise WorkspaceLeaseError("an effect cannot reacquire execution ownership")
        now = _time(self._clock())
        if current is not None and now < current.updated_at:
            raise WorkspaceLeaseError("host lease clock moved backwards")
        lease = WorkspaceLease(scope, owner_id, 1 if current is None else current.epoch + 1,
                               LeaseStatus.ACTIVE, now, now, now + timedelta(seconds=ttl), now)
        return self._plan(lease, head, "workspace.lease_acquired")

    def plan_renew(self, lease: WorkspaceLease, *, ttl_seconds: float = 30) -> LeasePlan:
        ttl = _ttl(ttl_seconds)
        current, head, now = self._current(lease, active=True)
        deadline = now + timedelta(seconds=ttl)
        if deadline <= current.expires_at:
            raise WorkspaceLeaseError("heartbeat must extend the existing deadline")
        updated = replace(current, heartbeat_at=now, expires_at=deadline, updated_at=now)
        return self._plan(updated, head, "workspace.lease_heartbeat")

    def plan_release(
        self, lease: WorkspaceLease, *, fence_evidence_digest: str,
        reason_code="worker_completed",
    ) -> LeasePlan:
        current, head, now = self._current(lease)
        if current.status is not LeaseStatus.ACTIVE:
            raise WorkspaceLeaseError("only an active owner can release its lease")
        _identifier(reason_code, "reason_code")
        _digest(fence_evidence_digest, "fence_evidence_digest")
        return self._plan(replace(current, status=LeaseStatus.RELEASED, updated_at=now), head,
                          "workspace.lease_released", reason_code=reason_code,
                          fence_evidence_digest=fence_evidence_digest)

    def plan_mark_unknown(self, lease: WorkspaceLease, *, reason_code: str) -> LeasePlan:
        current, head, now = self._current(lease)
        if current.status is not LeaseStatus.ACTIVE:
            raise WorkspaceLeaseError("only an active lease can become unknown")
        _identifier(reason_code, "reason_code")
        return self._plan(replace(current, status=LeaseStatus.UNKNOWN, updated_at=now), head,
                          "workspace.lease_unknown", reason_code=reason_code)

    def plan_revoke(
        self, lease: WorkspaceLease, *, actor_id: str, fence_evidence_digest: str,
        reason_code="worker_fenced",
    ) -> LeasePlan:
        current, head, now = self._current(lease)
        if current.status not in {LeaseStatus.ACTIVE, LeaseStatus.UNKNOWN}:
            raise WorkspaceLeaseError("only an unreleased owner can be revoked")
        if current.status is LeaseStatus.ACTIVE and now < current.expires_at:
            raise WorkspaceLeaseError("recovery cannot revoke a live active lease")
        _identifier(actor_id, "actor_id")
        _identifier(reason_code, "reason_code")
        _digest(fence_evidence_digest, "fence_evidence_digest")
        return self._plan(replace(current, status=LeaseStatus.REVOKED, updated_at=now), head,
                          "workspace.lease_revoked", actor_id=actor_id, reason_code=reason_code,
                          fence_evidence_digest=fence_evidence_digest)

    def commit(self, plan: LeasePlan) -> WorkspaceLease:
        if not isinstance(plan, LeasePlan):
            raise TypeError("a typed lease event plan is required")
        self.store.append_batch((plan.event,), expected_heads=plan.expected_heads)
        return plan.lease

    def renew(self, lease: WorkspaceLease, *, ttl_seconds: float = 30) -> WorkspaceLease:
        return self.commit(self.plan_renew(lease, ttl_seconds=ttl_seconds))
