"""Authenticated decisions over a bounded host-registered review catalog.

The application records decisions, never execution authority. Complete review
text is a private immutable artifact; only exact identities and digests enter
the Ledger. The original domain decision and its authenticated receipt commit
in one transaction, guarded by source state and current credential admission.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timezone
import json
import re
from types import MappingProxyType
from uuid import UUID, uuid4

from aetheros.approvals.adapters import (
    GitHubApprovalAdapter, TestApprovalAdapter, WorkspaceApprovalAdapter,
)
from aetheros.approvals.credentials import MAX_TTL_SECONDS
from aetheros.approvals.models import ApprovalError
from aetheros.delivery.artifacts import DeliveryArtifactStore
from aetheros.effects.gateway import content_digest
from aetheros.ledger import (
    ConcurrentAppendError, EventAppend, GENESIS_HASH, LedgerDeadlineError, SQLiteEventStore,
)
from aetheros.ledger.models import canonical_json, utc_timestamp
from aetheros.security.approval import decide

MAX_REVIEWS = 1000
CATALOG_STREAM = "approval-catalog:v1"
_REGISTERED = "approval.review_registered"
_DECIDED = "approval.authenticated_decision"
_KINDS = {"workspace", "test", "github"}
_ADAPTER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
_HEX = re.compile(r"[0-9a-f]{64}\Z")
_ACTION = re.compile(r"sha256:[0-9a-f]{64}\Z")
_META = {"version", "review_id", "adapter_key", "reference", "kind", "owner_id",
         "request_id", "action_digest", "review_digest", "expires_at"}
_RECEIPT = {"version", "decision_id", "review_id", "owner_id", "request_id", "action_digest",
            "review_digest", "decision", "credential_id", "credential_stream_id",
            "credential_stream_head", "decided_at", "source_events"}


def _identifier(value, limit=256):
    if (type(value) is not str or not 1 <= len(value) <= limit or value != value.strip()
            or any(ord(character) < 32 or ord(character) == 127 for character in value)):
        raise ValueError("invalid bounded identifier")
    return value


def _uuid(value):
    if type(value) is not str or str(UUID(value)) != value:
        raise ValueError("invalid canonical review identifier")
    return value


def _time(value):
    if type(value) is not str:
        raise ValueError("invalid review timestamp")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None or utc_timestamp(parsed) != value:
        raise ValueError("invalid canonical review timestamp")
    return parsed


def _merge_heads(*groups):
    heads = {}
    for group in groups:
        for stream, head in group.items():
            if stream in heads and heads[stream] != head:
                raise ConcurrentAppendError("review dependency changed")
            heads[stream] = head
    return heads


class ApprovalInbox:
    """Host-only registration and authenticated owner-only review decisions."""

    def __init__(self, store, credentials, artifacts, adapters, *, clock=None):
        if not isinstance(store, SQLiteEventStore) or credentials.store is not store:
            raise ValueError("approval credentials and inbox must share one Ledger")
        if not isinstance(artifacts, DeliveryArtifactStore) or not isinstance(adapters, Mapping):
            raise TypeError("approval inbox requires private artifacts and host adapters")
        if not 1 <= len(adapters) <= 64:
            raise ValueError("approval inbox requires a bounded adapter registry")
        checked = {}
        for key, adapter in adapters.items():
            if (type(key) is not str or _ADAPTER.fullmatch(key) is None
                    or not isinstance(adapter, (WorkspaceApprovalAdapter, TestApprovalAdapter,
                                                GitHubApprovalAdapter))
                    or adapter.store is not store):
                raise ValueError("adapters must use the inbox Ledger and a fixed host key")
            for root in adapter.workspace_roots:
                for private in (artifacts.root, credentials.artifacts.root):
                    if private == root or private.is_relative_to(root):
                        raise ValueError("approval artifacts must be outside editable workspaces")
            checked[key] = adapter
        self.store, self.credentials, self.artifacts = store, credentials, artifacts
        self.adapters = MappingProxyType(checked)
        self._clock = clock or credentials.now

    @staticmethod
    def stream_id(review_id):
        return "approval-review:" + _uuid(review_id)

    def now(self):
        value = self._clock()
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("approval clock must return an aware datetime")
        return value.astimezone(timezone.utc)

    @staticmethod
    def _validate_meta(value):
        if not isinstance(value, Mapping) or set(value) != _META:
            raise ValueError("invalid review catalog schema")
        if type(value["version"]) is not int or value["version"] != 1:
            raise ValueError("invalid review catalog version")
        _uuid(value["review_id"])
        if _ADAPTER.fullmatch(_identifier(value["adapter_key"], 64)) is None:
            raise ValueError("invalid adapter key")
        for field in ("reference", "owner_id", "request_id"):
            _identifier(value[field])
        if (value["kind"] not in _KINDS or type(value["action_digest"]) is not str
                or _ACTION.fullmatch(value["action_digest"]) is None
                or type(value["review_digest"]) is not str
                or _HEX.fullmatch(value["review_digest"]) is None):
            raise ValueError("invalid review binding")
        _time(value["expires_at"])

    def _catalog(self):
        try:
            events = self.store.verify_stream(CATALOG_STREAM)
            if len(events) > MAX_REVIEWS:
                raise ValueError("catalog limit exceeded")
            entries, requests = {}, set()
            for event in events:
                if event.event_type != _REGISTERED:
                    raise ValueError("invalid catalog event")
                entry = dict(event.payload)
                self._validate_meta(entry)
                identity = (entry["owner_id"], entry["request_id"])
                if entry["review_id"] in entries or identity in requests:
                    raise ValueError("duplicate catalog identity")
                entries[entry["review_id"]] = entry
                requests.add(identity)
            return entries, events[-1].event_hash if events else GENESIS_HASH
        except Exception:
            raise ApprovalError("approval_catalog_invalid", 409) from None

    @staticmethod
    def _envelope(review_id, adapter_key, reference, adapter, snapshot):
        request = snapshot.request
        return {
            "version": 1, "review_id": review_id, "adapter_key": adapter_key,
            "reference": reference, "kind": adapter.kind, "owner_id": request.user_id,
            "request_id": request.request_id, "action_digest": request.action_digest,
            "expires_at": utc_timestamp(snapshot.expires_at),
            "summary": snapshot.summary, "details": snapshot.details,
        }

    def register(self, adapter_key, reference, *, expected_heads=None):
        """Register an existing unclaimed review; called only by the trusted host."""
        if type(adapter_key) is not str or adapter_key not in self.adapters:
            raise ApprovalError("unknown_review_adapter", 400)
        try:
            _identifier(reference)
            adapter = self.adapters[adapter_key]
            if adapter.store is not self.store:
                raise ApprovalError("review_unavailable", 409)
            snapshot = adapter.snapshot(reference)
            if snapshot.decision is not None:
                raise ApprovalError("review_already_decided", 409)
            if self.now() >= snapshot.expires_at:
                raise ApprovalError("review_expired", 409)
            entries, catalog_head = self._catalog()
            for entry in entries.values():
                if (entry["owner_id"], entry["request_id"]) == (
                    snapshot.request.user_id, snapshot.request.request_id,
                ):
                    if (entry["adapter_key"] == adapter_key and entry["reference"] == reference
                            and entry["action_digest"] == snapshot.request.action_digest):
                        return entry["review_id"]
                    raise ApprovalError("review_already_registered", 409)
            if len(entries) >= MAX_REVIEWS:
                raise ApprovalError("approval_catalog_full", 409)
            review_id = str(uuid4())
            envelope = self._envelope(review_id, adapter_key, reference, adapter, snapshot)
            digest = self.artifacts.save(review_id, envelope)
            metadata = {key: value for key, value in envelope.items()
                        if key not in {"summary", "details"}}
            metadata["review_digest"] = digest
            self._validate_meta(metadata)
            self.store.append_batch([
                EventAppend(CATALOG_STREAM, _REGISTERED, adapter.actor_id, metadata),
                EventAppend(self.stream_id(review_id), _REGISTERED, adapter.actor_id, metadata),
            ], expected_heads=_merge_heads(snapshot.expected_heads, expected_heads or {}, {
                CATALOG_STREAM: catalog_head, self.stream_id(review_id): GENESIS_HASH,
            }))
            return review_id
        except ApprovalError:
            raise
        except ConcurrentAppendError:
            raise ApprovalError("review_changed", 409) from None
        except Exception:
            raise ApprovalError("review_unavailable", 409) from None

    def _owned(self, principal, review_id):
        self.credentials.guard(principal)
        try:
            _uuid(review_id)
        except (ValueError, TypeError, AttributeError):
            raise ApprovalError("review_not_found", 404) from None
        entries, catalog_head = self._catalog()
        entry = entries.get(review_id)
        # This check precedes every private review artifact read.
        if entry is None or entry["owner_id"] != principal.owner_id:
            raise ApprovalError("review_not_found", 404)
        return entry, self._review_history(entry), catalog_head

    def _review_history(self, entry):
        try:
            events = self.store.verify_stream(self.stream_id(entry["review_id"]))
            if (not 1 <= len(events) <= 2 or events[0].event_type != _REGISTERED
                    or dict(events[0].payload) != entry):
                raise ValueError("invalid registered review history")
            return events
        except Exception:
            raise ApprovalError("review_integrity_error", 409) from None

    def _artifact(self, entry):
        try:
            envelope = self.artifacts.load(
                entry["review_id"], expected_digest=entry["review_digest"],
            ).to_dict()
            if (set(envelope) != (_META - {"review_digest"}) | {"summary", "details"}
                    or any(envelope[key] != entry[key]
                           or type(envelope[key]) is not type(entry[key])
                           for key in _META - {"review_digest"})
                    or type(envelope["summary"]) is not str
                    or not 1 <= len(envelope["summary"]) <= 512
                    or not isinstance(envelope["details"], dict)):
                raise ValueError("private review binding differs")
            return envelope
        except Exception:
            raise ApprovalError("review_integrity_error", 409) from None

    def _receipt(self, entry, events):
        return self.verify_receipt(self.store, entry, events)

    @staticmethod
    def verify_receipt(store, entry, events):
        """Check a verified review stream without restoring its private artifact or adapter."""
        if len(events) == 1:
            return None
        try:
            last = events[-1]
            receipt = json.loads(canonical_json(last.payload))
            if (last.event_type != _DECIDED or last.actor_id != entry["owner_id"]
                    or set(receipt) != _RECEIPT
                    or type(receipt["version"]) is not int or receipt["version"] != 1
                    or receipt["decision"] not in {"approved", "denied"}
                    or any(receipt[key] != entry[key] for key in (
                        "review_id", "owner_id", "request_id", "action_digest", "review_digest"))):
                raise ValueError("invalid authenticated decision")
            for field in ("decision_id", "credential_id"):
                _uuid(receipt[field])
            if (receipt["credential_stream_id"] != "approval-credential:" + receipt["credential_id"]
                    or _HEX.fullmatch(receipt["credential_stream_head"]) is None):
                raise ValueError("invalid credential reference")
            decided_at = _time(receipt["decided_at"])
            credential_events = store.verify_stream(receipt["credential_stream_id"])
            if not 1 <= len(credential_events) <= 2:
                raise ValueError("credential admission is missing")
            admitted = credential_events[0]
            admission = admitted.payload
            if (admitted.event_type != "approval.credential_issued"
                    or admitted.event_hash != receipt["credential_stream_head"]
                    or set(admission) != {"version", "credential_id", "owner_id", "issued_at",
                                          "expires_at", "artifact_digest"}
                    or type(admission["version"]) is not int or admission["version"] != 1
                    or admission["credential_id"] != receipt["credential_id"]
                    or admission["owner_id"] != receipt["owner_id"]
                    or _HEX.fullmatch(admission["artifact_digest"]) is None):
                raise ValueError("credential admission does not bind this owner")
            issued_at = datetime.fromisoformat(admission["issued_at"])
            expires_at = datetime.fromisoformat(admission["expires_at"])
            if (issued_at.tzinfo is None or issued_at.utcoffset() is None
                    or expires_at.tzinfo is None or expires_at.utcoffset() is None
                    or not 1 <= (expires_at - issued_at).total_seconds() <= MAX_TTL_SECONDS
                    or not issued_at <= decided_at < expires_at):
                raise ValueError("decision lies outside credential admission")
            if len(credential_events) == 2:
                revoked = credential_events[-1]
                if (revoked.event_type != "approval.credential_revoked"
                        or dict(revoked.payload) != {"credential_id": receipt["credential_id"],
                                                    "reason": "host_revoked"}):
                    raise ValueError("invalid credential revocation history")
            references = receipt["source_events"]
            if type(references) is not list or len(references) != 1:
                raise ValueError("invalid original decision reference")
            reference = references[0]
            stream_prefix, event_type, decision_key = {
                "workspace": ("task:", "workspace.approval_decided", "decision"),
                "test": ("test-run:", "test.decision_recorded", "status"),
                "github": ("github-delivery:", "github.decision_recorded", "status"),
            }[entry["kind"]]
            if (set(reference) != {"stream_id", "event_id", "event_type", "payload_digest"}
                    or reference["stream_id"] != stream_prefix + entry["reference"]
                    or reference["event_type"] != event_type):
                raise ValueError("misbound original decision reference")
            source_events = store.verify_stream(reference["stream_id"])
            matches = [event for event in source_events if event.event_id == reference["event_id"]]
            if len(matches) != 1:
                raise ValueError("original decision is missing")
            source = matches[0]
            if (source.event_type != event_type or source.actor_id != entry["owner_id"]
                    or content_digest(source.payload) != reference["payload_digest"]
                    or any(source.payload.get(key) != entry[key]
                           for key in ("request_id", "action_digest"))
                    or source.payload.get("decided_by") != entry["owner_id"]
                    or source.payload.get(decision_key) != receipt["decision"]):
                raise ValueError("original decision differs from authenticated receipt")
            return receipt
        except Exception:
            raise ApprovalError("review_integrity_error", 409) from None

    def _snapshot(self, entry, envelope):
        adapter = self.adapters.get(entry["adapter_key"])
        if adapter is None or adapter.kind != entry["kind"] or adapter.store is not self.store:
            raise ApprovalError("review_unavailable", 409)
        try:
            snapshot = adapter.snapshot(entry["reference"])
            expected = self._envelope(
                entry["review_id"], entry["adapter_key"], entry["reference"], adapter, snapshot,
            )
            if canonical_json(expected) != canonical_json(envelope):
                raise ApprovalError("review_changed", 409)
            if snapshot.decision is not None:
                raise ApprovalError("review_already_decided", 409)
            return adapter, snapshot
        except ApprovalError:
            raise
        except Exception:
            raise ApprovalError("review_unavailable", 409) from None

    @staticmethod
    def _view(entry, envelope, status, *, receipt=None, reason=None):
        result = {key: entry[key] for key in (
            "review_id", "kind", "owner_id", "request_id", "action_digest",
            "review_digest", "expires_at",
        )}
        result.update({"status": status, "summary": envelope["summary"],
                       "details": envelope["details"]})
        if receipt is not None:
            result["receipt"] = receipt
        if reason is not None:
            result["reason"] = reason
        return result

    def get_review(self, principal, review_id):
        entry, events, _ = self._owned(principal, review_id)
        envelope = self._artifact(entry)
        receipt = self._receipt(entry, events)
        if receipt is not None:
            result = self._view(entry, envelope, receipt["decision"], receipt=receipt)
        elif self.now() >= _time(entry["expires_at"]):
            result = self._view(entry, envelope, "expired", reason="review_expired")
        else:
            try:
                self._snapshot(entry, envelope)
                result = self._view(entry, envelope, "pending")
            except ApprovalError as error:
                result = self._view(entry, envelope, "unavailable", reason=error.code)
        self.credentials.guard(principal)
        return result

    def list_reviews(self, principal):
        self.credentials.guard(principal)
        entries, _ = self._catalog()
        result = []
        summaries = {"workspace": "Review a workspace edit", "test": "Review isolated Python tests",
                     "github": "Review a draft pull request"}
        for entry in entries.values():
            if entry["owner_id"] != principal.owner_id:
                continue
            events = self._review_history(entry)
            receipt = self._receipt(entry, events)
            status = receipt["decision"] if receipt else (
                "expired" if self.now() >= _time(entry["expires_at"]) else "pending")
            view = self._view(entry, {"summary": summaries[entry["kind"]], "details": {}},
                              status, receipt=receipt)
            # The list is bounded metadata. Only get_review verifies current
            # private artifacts/source policy before rendering an approval form.
            view["availability_checked"] = False
            result.append(view)
        self.credentials.guard(principal)
        return result

    def record_decision(
        self, principal, review_id, *, request_id, action_digest, review_digest, decision,
    ):
        credential_heads = self.credentials.guard(principal)
        if type(decision) is not str or decision not in {"approved", "denied"}:
            raise ApprovalError("invalid_decision", 400)
        entry, events, catalog_head = self._owned(principal, review_id)
        if any(type(value) is not str or value != entry[key] for key, value in (
            ("request_id", request_id), ("action_digest", action_digest),
            ("review_digest", review_digest),
        )):
            raise ApprovalError("review_binding_mismatch", 409)
        envelope = self._artifact(entry)
        existing = self._receipt(entry, events)
        if existing is not None:
            if existing["decision"] != decision:
                raise ApprovalError("decision_conflict", 409)
            self.credentials.guard(principal)
            return self._view(entry, envelope, decision, receipt=existing)
        if self.now() >= _time(entry["expires_at"]):
            raise ApprovalError("review_expired", 409)
        adapter, snapshot = self._snapshot(entry, envelope)
        approval = decide(snapshot.request, actor_id=principal.owner_id,
                          action_digest=action_digest, approve=decision == "approved")
        try:
            plan = adapter.plan_decision(snapshot, approval)
            if len(plan.events) != 1:
                raise ApprovalError("review_already_decided", 409)
            original = tuple(replace(event, event_id=event.event_id or str(uuid4()))
                             for event in plan.events)
            receipt = {
                "version": 1, "decision_id": str(uuid4()), "review_id": review_id,
                "owner_id": principal.owner_id, "request_id": request_id,
                "action_digest": action_digest, "review_digest": review_digest,
                "decision": decision, "credential_id": principal.credential_id,
                "credential_stream_id": principal.stream_id,
                "credential_stream_head": principal.stream_head,
                "decided_at": utc_timestamp(self.now()),
                "source_events": [{"stream_id": event.stream_id, "event_id": event.event_id,
                                   "event_type": event.event_type,
                                   "payload_digest": content_digest(event.payload)}
                                  for event in original],
            }
            heads = _merge_heads(
                credential_heads, self.credentials.guard(principal), snapshot.expected_heads,
                plan.expected_heads, {CATALOG_STREAM: catalog_head,
                                      self.stream_id(review_id): events[-1].event_hash},
            )
            self.store.append_batch([
                *original,
                EventAppend(self.stream_id(review_id), _DECIDED, principal.owner_id, receipt),
            ], expected_heads=heads,
                not_after=min(principal.expires_at, snapshot.expires_at),
                clock=self.credentials.now)
        except ApprovalError:
            raise
        except LedgerDeadlineError:
            self.credentials.guard(principal)
            raise ApprovalError("review_expired", 409) from None
        except ConcurrentAppendError:
            self.credentials.guard(principal)
            raise ApprovalError("review_changed", 409) from None
        except Exception:
            raise ApprovalError("review_unavailable", 409) from None
        self.credentials.guard(principal)
        return self._view(entry, envelope, decision, receipt=receipt)
