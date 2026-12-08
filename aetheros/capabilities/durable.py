"""Owner-scoped, append-only capability admission over private manifests.

The host provisions this administrative API. An ApprovalRequest is a decision
record, not proof of an authenticated network caller. Each admission rereads
verified Ledger state; callers consume its guards in their own atomic batch.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import hashlib
import re
from typing import TYPE_CHECKING, Any
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from aetheros.ledger import (
    EventAppend, GENESIS_HASH, LedgerEvent, LedgerIntegrityError, SQLiteEventStore,
    canonical_json,
)
from aetheros.security.approval import ApprovalRequest, ApprovalStatus

from .manifest import CapabilityManifest
from .registry import (
    CapabilityAdmissionError, CapabilityPin, CapabilityRegistry, CapabilitySnapshot,
    TrustRecord,
)

if TYPE_CHECKING:
    from aetheros.delivery.artifacts import DeliveryArtifactStore


MAX_MANIFEST_BYTES = 64 * 1024
MAX_MANIFEST_ENTRIES = 128
MAX_HISTORY_EVENTS = 256
MAX_READ_EVENTS = 4096
_HEX = re.compile(r"[0-9a-f]{64}\Z")
_REASON = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_COLLECTIONS = {"network_hosts", "filesystem_read", "filesystem_write", "commands", "secrets"}
_MANIFEST_FIELDS = _COLLECTIONS | {"plugin_id", "version", "model_access", "child_agents"}
_TRUST_FIELDS = {
    "version", "owner_id", "plugin_id", "plugin_version", "manifest_digest",
    "manifest_id", "artifact_digest", "request_id",
}
_PIN_FIELDS = {
    "version", "owner_id", "session_id", "plugin_id", "plugin_version", "manifest_digest",
    "manifest_id", "artifact_digest", "trust_head", "previous_pin_head",
}
_OPERATION_FIELDS = {
    "version", "owner_id", "request_id", "kind", "intent_digest", "target_stream",
    "target_event_id", "target_payload_digest",
}


def _identifier(value: Any, *, limit: int = 256) -> str:
    if (
        type(value) is not str or not value or value.strip() != value or len(value) > limit
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise CapabilityAdmissionError("invalid or unbounded capability identifier")
    try:
        if len(value.encode("utf-8")) > limit * 4:
            raise ValueError
    except (UnicodeError, ValueError):
        raise CapabilityAdmissionError("invalid capability text encoding") from None
    return value


def _hex(value: Any) -> str:
    if type(value) is not str or _HEX.fullmatch(value) is None:
        raise CapabilityAdmissionError("invalid capability digest")
    return value


def _uuid(value: Any) -> str:
    try:
        if type(value) is not str or str(UUID(value)) != value:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise CapabilityAdmissionError("invalid capability event or artifact identity") from None
    return value


def _digest(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _manifest_data(value: Any) -> CapabilityManifest:
    if not isinstance(value, Mapping) or set(value) != _MANIFEST_FIELDS:
        raise CapabilityAdmissionError("capability manifest schema is not closed")
    _identifier(value["plugin_id"])
    _identifier(value["version"])
    if type(value["model_access"]) is not bool or type(value["child_agents"]) is not bool:
        raise CapabilityAdmissionError("capability flags must be booleans")
    for name in _COLLECTIONS:
        entries = value[name]
        if type(entries) not in (list, tuple) or len(entries) > MAX_MANIFEST_ENTRIES:
            raise CapabilityAdmissionError("capability entries exceed the schema bounds")
        for entry in entries:
            _identifier(entry, limit=4096)
        if list(entries) != sorted(set(entries)):
            raise CapabilityAdmissionError("capability manifest is not canonical")
    raw = canonical_json(value).encode("utf-8")
    if len(raw) > MAX_MANIFEST_BYTES:
        raise CapabilityAdmissionError("capability manifest exceeds the size bound")
    manifest = CapabilityManifest(**{
        name: tuple(data) if name in _COLLECTIONS else data for name, data in value.items()
    })
    if canonical_json(manifest.to_dict()).encode("utf-8") != raw:
        raise CapabilityAdmissionError("capability manifest is not canonical")
    return manifest


def _manifest(value: CapabilityManifest) -> CapabilityManifest:
    if type(value) is not CapabilityManifest:
        raise CapabilityAdmissionError("a typed capability manifest is required")
    return _manifest_data(value.to_dict())


@dataclass(frozen=True, slots=True)
class _Trust:
    manifest: CapabilityManifest = field(repr=False)
    record: TrustRecord
    event: LedgerEvent
    manifest_id: str
    artifact_digest: str
    grants: Mapping[str, LedgerEvent]


@dataclass(frozen=True, slots=True)
class _Pin:
    pin: CapabilityPin
    event: LedgerEvent
    grant: LedgerEvent
    trust: _Trust


class _Read:
    """One operation's read set; never retained as cached authority."""

    def __init__(self, store: SQLiteEventStore) -> None:
        self.store = store
        self.heads: dict[str, str] = {}
        self.events: dict[str, tuple[LedgerEvent, ...]] = {}
        self.trust: dict[str, _Trust | None] = {}
        self.count = 0

    def stream(self, stream_id: str) -> tuple[LedgerEvent, ...]:
        if stream_id not in self.events:
            try:
                events = self.store.verify_stream(stream_id)
            except LedgerIntegrityError:
                raise CapabilityAdmissionError("capability Ledger history is corrupt") from None
            if len(events) > MAX_HISTORY_EVENTS or self.count + len(events) > MAX_READ_EVENTS:
                raise CapabilityAdmissionError("capability history exceeds the bounded read limit")
            for event in events:
                _uuid(event.event_id)
                _identifier(event.actor_id)
                if event.stream_id != stream_id:
                    raise CapabilityAdmissionError("capability event is on the wrong stream")
            self.events[stream_id] = events
            self.heads[stream_id] = events[-1].event_hash if events else GENESIS_HASH
            self.count += len(events)
        return self.events[stream_id]

    def can_append(self, stream_id: str) -> None:
        if len(self.stream(stream_id)) >= MAX_HISTORY_EVENTS:
            raise CapabilityAdmissionError("capability history has reached its write limit")


class DurableCapabilityRegistry(CapabilityRegistry):
    """Persist exact owner grants and explicit session pin generations.

    New review requests create new grant generations, including reviews of the
    same manifest. A session must explicitly migrate before using a replacement
    grant. Replay of a superseded request cannot revive its grant or pin.
    """

    durable = True

    def __init__(
        self, store: SQLiteEventStore, artifacts: DeliveryArtifactStore, *,
        owner_id: str, actor_id: str = "aetheros:capability-admin",
    ) -> None:
        # DeliveryArtifactStore indirectly imports capabilities through workspace
        # operations. Keep the runtime import out of module initialization.
        from aetheros.delivery.artifacts import DeliveryArtifactStore

        if not isinstance(store, SQLiteEventStore) or not isinstance(artifacts, DeliveryArtifactStore):
            raise TypeError("durable capabilities require a SQLite Ledger and private artifact store")
        self.store = store
        self.artifacts = artifacts
        self.owner_id = _identifier(owner_id)
        self.actor_id = _identifier(actor_id)

    def _stream_id(self, kind: str, **identities: str) -> str:
        return f"capability-{kind}:v1:" + _digest({"owner_id": self.owner_id, **identities})

    def trust_stream_id(self, plugin_id: str, manifest_digest: str) -> str:
        return self._stream_id(
            "trust", plugin_id=_identifier(plugin_id), manifest_digest=_hex(manifest_digest),
        )

    def pin_stream_id(self, session_id: str, plugin_id: str) -> str:
        return self._stream_id(
            "pin", session_id=_identifier(session_id), plugin_id=_identifier(plugin_id),
        )

    def request_stream_id(self, request_id: str) -> str:
        return self._stream_id("request", request_id=_identifier(request_id))

    def _manifest_id(self, plugin_id: str, manifest_digest: str) -> str:
        identity = _digest({
            "owner_id": self.owner_id, "plugin_id": plugin_id, "manifest_digest": manifest_digest,
        })
        return str(uuid5(NAMESPACE_URL, "urn:aetheros:capability-manifest:v1:" + identity))

    def _artifact_payload(self, manifest: CapabilityManifest) -> dict[str, Any]:
        return {
            "version": 1, "kind": "capability_manifest", "owner_id": self.owner_id,
            "manifest": manifest.to_dict(),
        }

    def _load_manifest(self, payload: Mapping[str, Any]) -> CapabilityManifest:
        from aetheros.delivery.artifacts import DeliveryArtifactError

        if _uuid(payload["manifest_id"]) != self._manifest_id(
            payload["plugin_id"], payload["manifest_digest"],
        ):
            raise CapabilityAdmissionError("capability artifact identity is misbound")
        try:
            data = self.artifacts.load(
                payload["manifest_id"], expected_digest=_hex(payload["artifact_digest"]),
            ).to_dict()
            if (
                set(data) != {"version", "kind", "owner_id", "manifest"}
                or type(data["version"]) is not int or data["version"] != 1
                or data["kind"] != "capability_manifest" or data["owner_id"] != self.owner_id
            ):
                raise ValueError
            manifest = _manifest_data(data["manifest"])
            if (
                manifest.plugin_id != payload["plugin_id"]
                or manifest.version != payload["plugin_version"]
                or manifest.digest != payload["manifest_digest"]
            ):
                raise ValueError
        except (DeliveryArtifactError, KeyError, TypeError, ValueError, OSError):
            raise CapabilityAdmissionError("capability artifact is missing, corrupt or misbound") from None
        return manifest

    def _schema(self, payload: Mapping[str, Any], fields: set[str]) -> None:
        if (
            not isinstance(payload, Mapping) or set(payload) != fields
            or type(payload.get("version")) is not int
            or payload["version"] != 1 or payload["owner_id"] != self.owner_id
        ):
            raise CapabilityAdmissionError("capability event schema or owner is invalid")

    def _operation(self, read: _Read, request_id: str) -> LedgerEvent | None:
        events = read.stream(self.request_stream_id(request_id))
        if not events:
            return None
        if len(events) != 1 or events[0].event_type != "capability.operation_recorded":
            raise CapabilityAdmissionError("capability request history is invalid")
        event = events[0]
        payload = event.payload
        self._schema(payload, _OPERATION_FIELDS)
        kind = payload["kind"]
        if type(kind) is not str or kind not in {"review", "revoke", "migrate"}:
            raise CapabilityAdmissionError("capability operation is unknown")
        prefix = "capability-pin:v1:" if kind == "migrate" else "capability-trust:v1:"
        if (
            payload["request_id"] != request_id or type(payload["target_stream"]) is not str
            or not payload["target_stream"].startswith(prefix)
        ):
            raise CapabilityAdmissionError("capability operation is misbound")
        _hex(payload["target_stream"][len(prefix):])
        _hex(payload["intent_digest"])
        _hex(payload["target_payload_digest"])
        _uuid(payload["target_event_id"])
        return event

    def _intent(self, kind: str, payload: Mapping[str, Any]) -> str:
        data = {name: payload[name] for name in (
            "version", "owner_id", "request_id", "plugin_id", "plugin_version", "manifest_digest",
        )}
        data["kind"] = kind
        if kind == "review":
            data.update(approved=payload["approved"], action_digest=payload["action_digest"])
        elif kind == "revoke":
            data["reason_code"] = payload["reason_code"]
        else:
            data.update(session_id=payload["session_id"], action_digest=payload["action_digest"])
        return _digest(data)

    def _operation_payload(self, kind: str, event: EventAppend | LedgerEvent) -> dict[str, Any]:
        return {
            "version": 1, "owner_id": self.owner_id, "request_id": event.payload["request_id"],
            "kind": kind, "intent_digest": self._intent(kind, event.payload),
            "target_stream": event.stream_id, "target_event_id": event.event_id,
            "target_payload_digest": _digest(event.payload),
        }

    def _linked_operation(self, read: _Read, kind: str, event: LedgerEvent) -> None:
        request_id = _identifier(event.payload["request_id"])
        receipt = self._operation(read, request_id)
        if (
            receipt is None or dict(receipt.payload) != self._operation_payload(kind, event)
            or receipt.actor_id != event.actor_id
        ):
            raise CapabilityAdmissionError("capability event has no exact atomic operation receipt")

    def _trust(self, read: _Read, plugin_id: str, manifest_digest: str) -> _Trust | None:
        stream_id = self.trust_stream_id(plugin_id, manifest_digest)
        if stream_id in read.trust:
            return read.trust[stream_id]
        events = read.stream(stream_id)
        if not events:
            read.trust[stream_id] = None
            return None
        manifest = None
        identity = None
        previous = None
        approved = False
        grants: dict[str, LedgerEvent] = {}
        for event in events:
            payload = event.payload
            if event.event_type == "capability.reviewed":
                extra = {"approved", "reviewed_by", "action_digest"}
                kind = "review"
            elif event.event_type == "capability.revoked":
                extra = {"grant_head", "reason_code", "revoked_by"}
                kind = "revoke"
            else:
                raise CapabilityAdmissionError("unknown capability trust event")
            self._schema(payload, _TRUST_FIELDS | extra)
            if payload["plugin_id"] != plugin_id or payload["manifest_digest"] != manifest_digest:
                raise CapabilityAdmissionError("capability trust identity is misbound")
            _identifier(payload["plugin_version"])
            _uuid(payload["manifest_id"])
            _hex(payload["artifact_digest"])
            artifact_identity = (
                payload["manifest_id"], payload["artifact_digest"], payload["plugin_version"],
            )
            if manifest is None:
                manifest = self._load_manifest(payload)
                identity = artifact_identity
            elif identity != artifact_identity:
                raise CapabilityAdmissionError("capability artifact changed within exact-digest history")
            self._linked_operation(read, kind, event)
            if kind == "review":
                if (
                    type(payload["approved"]) is not bool or payload["reviewed_by"] != self.owner_id
                    or payload["action_digest"] != f"sha256:{manifest_digest}"
                ):
                    raise CapabilityAdmissionError("capability review decision is misbound")
                approved = payload["approved"]
                if approved:
                    grants[event.event_hash] = event
            else:
                if (
                    previous is None or not approved or payload["grant_head"] != previous.event_hash
                    or payload["revoked_by"] != self.owner_id
                    or type(payload["reason_code"]) is not str
                    or _REASON.fullmatch(payload["reason_code"]) is None
                ):
                    raise CapabilityAdmissionError("capability revocation has no active exact grant")
                approved = False
            previous = event
        assert manifest is not None and previous is not None
        trust = _Trust(
            manifest,
            TrustRecord(plugin_id, manifest.version, manifest_digest, self.owner_id, approved),
            previous, previous.payload["manifest_id"], previous.payload["artifact_digest"], grants,
        )
        read.trust[stream_id] = trust
        return trust

    @staticmethod
    def _migration_action(payload: Mapping[str, Any]) -> str:
        body = {name: payload[name] for name in (
            "owner_id", "session_id", "plugin_id", "previous_pin_head", "plugin_version",
            "manifest_digest", "trust_head", "manifest_id", "artifact_digest",
        )}
        body["version"] = "aetheros.capability_migration.v1"
        return "sha256:" + _digest(body)

    def _pin(self, read: _Read, session_id: str, plugin_id: str) -> _Pin | None:
        stream_id = self.pin_stream_id(session_id, plugin_id)
        previous_head = GENESIS_HASH
        result = None
        for index, event in enumerate(read.stream(stream_id)):
            payload = event.payload
            expected_type = "capability.pinned" if index == 0 else "capability.migrated"
            extra = set() if index == 0 else {"request_id", "action_digest", "approved_by"}
            if event.event_type != expected_type:
                raise CapabilityAdmissionError("capability pin event order is invalid")
            self._schema(payload, _PIN_FIELDS | extra)
            if (
                payload["session_id"] != session_id or payload["plugin_id"] != plugin_id
                or payload["previous_pin_head"] != previous_head
            ):
                raise CapabilityAdmissionError("capability pin identity or generation is misbound")
            trust = self._trust(read, plugin_id, _hex(payload["manifest_digest"]))
            grant = None if trust is None else trust.grants.get(_hex(payload["trust_head"]))
            if (
                trust is None or grant is None or payload["plugin_version"] != trust.manifest.version
                or payload["manifest_id"] != trust.manifest_id
                or payload["artifact_digest"] != trust.artifact_digest
            ):
                raise CapabilityAdmissionError("capability pin has no exact reviewed grant")
            if index:
                if (
                    payload["approved_by"] != self.owner_id
                    or payload["action_digest"] != self._migration_action(payload)
                ):
                    raise CapabilityAdmissionError("capability migration decision is misbound")
                self._linked_operation(read, "migrate", event)
            result = _Pin(
                CapabilityPin(session_id, plugin_id, trust.manifest.version, trust.manifest.digest),
                event, grant, trust,
            )
            previous_head = event.event_hash
        return result

    def _approval(
        self, approval: ApprovalRequest, *, expected_digest: str | None = None,
        approved_only: bool = False,
    ) -> None:
        if (
            not isinstance(approval, ApprovalRequest) or type(approval.status) is not ApprovalStatus
            or approval.status is ApprovalStatus.PENDING
            or (approved_only and approval.status is not ApprovalStatus.APPROVED)
            or approval.user_id != self.owner_id or approval.decided_by != self.owner_id
        ):
            raise CapabilityAdmissionError("capability decision requires the exact owner and final approval")
        _identifier(approval.request_id)
        if (
            type(approval.action_digest) is not str or not approval.action_digest.startswith("sha256:")
            or (expected_digest is not None and approval.action_digest != expected_digest)
        ):
            raise CapabilityAdmissionError("capability approval is bound to another action")
        _hex(approval.action_digest[7:])

    def _request_matches(
        self, receipt: LedgerEvent, kind: str, payload: Mapping[str, Any],
        current: LedgerEvent | None,
    ) -> None:
        if receipt.payload["kind"] != kind or receipt.payload["intent_digest"] != self._intent(kind, payload):
            raise CapabilityAdmissionError("capability request identity was already used for another action")
        if (
            current is None or receipt.payload["target_stream"] != current.stream_id
            or receipt.payload["target_event_id"] != current.event_id
            or receipt.payload["target_payload_digest"] != _digest(current.payload)
        ):
            raise CapabilityAdmissionError("superseded capability request cannot be replayed")

    def _append(
        self, read: _Read, stream_id: str, event_type: str, payload: Mapping[str, Any], *,
        kind: str | None = None,
    ) -> None:
        read.can_append(stream_id)
        event = EventAppend(stream_id, event_type, self.actor_id, payload, str(uuid4()))
        events = [event]
        if kind is not None:
            request_stream = self.request_stream_id(payload["request_id"])
            if read.stream(request_stream):
                raise CapabilityAdmissionError("capability request identity has already been consumed")
            events.append(EventAppend(
                request_stream, "capability.operation_recorded", self.actor_id,
                self._operation_payload(kind, event),
            ))
        self.store.append_batch(events, expected_heads=read.heads)

    def _trust_payload(
        self, manifest: CapabilityManifest, *, request_id: str, artifact_digest: str,
    ) -> dict[str, Any]:
        return {
            "version": 1, "owner_id": self.owner_id, "plugin_id": manifest.plugin_id,
            "plugin_version": manifest.version, "manifest_digest": manifest.digest,
            "manifest_id": self._manifest_id(manifest.plugin_id, manifest.digest),
            "artifact_digest": artifact_digest, "request_id": request_id,
        }

    def review(self, manifest: CapabilityManifest, *, approval: ApprovalRequest) -> TrustRecord:
        manifest = _manifest(manifest)
        self._approval(approval, expected_digest=f"sha256:{manifest.digest}")
        read = _Read(self.store)
        receipt = self._operation(read, approval.request_id)
        trust = self._trust(read, manifest.plugin_id, manifest.digest)
        payload = self._trust_payload(
            manifest, request_id=approval.request_id,
            artifact_digest=trust.artifact_digest if trust is not None else GENESIS_HASH,
        )
        payload.update(
            approved=approval.status is ApprovalStatus.APPROVED,
            reviewed_by=self.owner_id, action_digest=approval.action_digest,
        )
        if receipt is not None:
            self._request_matches(receipt, "review", payload, trust.event if trust else None)
            assert trust is not None
            return trust.record
        from aetheros.delivery.artifacts import DeliveryArtifactError

        try:
            payload["artifact_digest"] = self.artifacts.save(
                payload["manifest_id"], self._artifact_payload(manifest),
            )
        except (DeliveryArtifactError, OSError):
            raise CapabilityAdmissionError("capability manifest could not be published privately") from None
        self._append(
            read, self.trust_stream_id(manifest.plugin_id, manifest.digest),
            "capability.reviewed", payload, kind="review",
        )
        return TrustRecord(
            manifest.plugin_id, manifest.version, manifest.digest, self.owner_id, payload["approved"],
        )

    def revoke(
        self, manifest: CapabilityManifest, *, request_id: str, reason_code: str = "owner_revoked",
    ) -> TrustRecord:
        manifest = _manifest(manifest)
        _identifier(request_id)
        if type(reason_code) is not str or _REASON.fullmatch(reason_code) is None:
            raise CapabilityAdmissionError("capability revocation requires a bounded reason code")
        read = _Read(self.store)
        receipt = self._operation(read, request_id)
        trust = self._trust(read, manifest.plugin_id, manifest.digest)
        payload = self._trust_payload(
            manifest, request_id=request_id,
            artifact_digest=trust.artifact_digest if trust else GENESIS_HASH,
        )
        payload.update(
            grant_head=trust.event.event_hash if trust else GENESIS_HASH,
            reason_code=reason_code, revoked_by=self.owner_id,
        )
        if receipt is not None:
            self._request_matches(receipt, "revoke", payload, trust.event if trust else None)
            assert trust is not None
            return trust.record
        if trust is None or not trust.record.approved:
            raise CapabilityAdmissionError("there is no active exact capability grant to revoke")
        self._append(
            read, self.trust_stream_id(manifest.plugin_id, manifest.digest),
            "capability.revoked", payload, kind="revoke",
        )
        return TrustRecord(manifest.plugin_id, manifest.version, manifest.digest, self.owner_id, False)

    def _pin_payload(
        self, session_id: str, trust: _Trust, previous_pin_head: str,
    ) -> dict[str, Any]:
        return {
            "version": 1, "owner_id": self.owner_id, "session_id": session_id,
            "plugin_id": trust.manifest.plugin_id, "plugin_version": trust.manifest.version,
            "manifest_digest": trust.manifest.digest, "manifest_id": trust.manifest_id,
            "artifact_digest": trust.artifact_digest, "trust_head": trust.event.event_hash,
            "previous_pin_head": previous_pin_head,
        }

    def pin(self, session_id: str, manifest: CapabilityManifest) -> CapabilityPin:
        _identifier(session_id)
        manifest = _manifest(manifest)
        read = _Read(self.store)
        trust = self._trust(read, manifest.plugin_id, manifest.digest)
        if trust is None or not trust.record.approved:
            raise CapabilityAdmissionError("exact capability manifest has no active approved grant")
        existing = self._pin(read, session_id, manifest.plugin_id)
        if existing is not None:
            if (
                existing.pin.manifest_digest != manifest.digest
                or existing.grant.event_hash != trust.event.event_hash
            ):
                raise CapabilityAdmissionError("capability pin changes require an explicit migration")
            return existing.pin
        self._append(
            read, self.pin_stream_id(session_id, manifest.plugin_id), "capability.pinned",
            self._pin_payload(session_id, trust, GENESIS_HASH),
        )
        return CapabilityPin(session_id, manifest.plugin_id, manifest.version, manifest.digest)

    def get_pin(self, session_id: str, plugin_id: str) -> CapabilityPin | None:
        """Read historical state without asserting that its grant remains active."""
        pin = self._pin(_Read(self.store), _identifier(session_id), _identifier(plugin_id))
        return None if pin is None else pin.pin

    def require_pin(self, session_id: str, plugin_id: str) -> CapabilityPin:
        return self.admission_snapshot(session_id, plugin_id, owner_id=self.owner_id).pin

    def admission_snapshot(
        self, session_id: str, plugin_id: str, *, owner_id: str,
    ) -> CapabilitySnapshot:
        if _identifier(owner_id) != self.owner_id:
            raise CapabilityAdmissionError("capability registry belongs to another owner")
        read = _Read(self.store)
        pin = self._pin(read, _identifier(session_id), _identifier(plugin_id))
        if pin is None:
            raise CapabilityAdmissionError("session has no capability pin")
        if not pin.trust.record.approved or pin.grant.event_hash != pin.trust.event.event_hash:
            raise CapabilityAdmissionError("pinned capability grant is revoked or superseded")
        binding = _digest({
            "version": "aetheros.capability_admission.v1", "owner_id": self.owner_id,
            "session_id": session_id, "plugin_id": plugin_id, "plugin_version": pin.pin.version,
            "manifest_digest": pin.pin.manifest_digest, "manifest_id": pin.trust.manifest_id,
            "artifact_digest": pin.trust.artifact_digest, "trust_head": pin.grant.event_hash,
            "pin_head": pin.event.event_hash,
        })
        return CapabilitySnapshot(pin.pin, read.heads, binding, self.owner_id)

    def _migration(
        self, read: _Read, session_id: str, manifest: CapabilityManifest,
    ) -> tuple[_Pin, _Trust, dict[str, Any]]:
        previous = self._pin(read, session_id, manifest.plugin_id)
        if previous is None:
            raise CapabilityAdmissionError("there is no existing capability pin to migrate")
        target = self._trust(read, manifest.plugin_id, manifest.digest)
        if target is None or not target.record.approved:
            raise CapabilityAdmissionError("migration target has no active exact capability grant")
        return previous, target, self._pin_payload(session_id, target, previous.event.event_hash)

    def migration_digest(self, session_id: str, manifest: CapabilityManifest) -> str:
        """Bind a decision to this owner, session, old pin and exact target grant."""
        _, _, payload = self._migration(_Read(self.store), _identifier(session_id), _manifest(manifest))
        return self._migration_action(payload)

    def migrate_pin(
        self, session_id: str, manifest: CapabilityManifest, *, approval: ApprovalRequest,
    ) -> CapabilityPin:
        _identifier(session_id)
        manifest = _manifest(manifest)
        self._approval(approval, approved_only=True)
        read = _Read(self.store)
        receipt = self._operation(read, approval.request_id)
        previous, target, payload = self._migration(read, session_id, manifest)
        payload.update(
            request_id=approval.request_id, action_digest=approval.action_digest,
            approved_by=self.owner_id,
        )
        if receipt is not None:
            self._request_matches(receipt, "migrate", payload, previous.event)
            if previous.grant.event_hash != target.event.event_hash:
                raise CapabilityAdmissionError("migration target grant has been superseded")
            return previous.pin
        if approval.action_digest != self._migration_action(payload):
            raise CapabilityAdmissionError("migration approval is stale or bound to another action")
        self._append(
            read, self.pin_stream_id(session_id, manifest.plugin_id), "capability.migrated",
            payload, kind="migrate",
        )
        return CapabilityPin(session_id, manifest.plugin_id, manifest.version, manifest.digest)
