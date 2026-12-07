"""Short-lived, host-provisioned credentials for the approval HTTP boundary.

Only a SHA-256 verifier of the random 256-bit bearer secret is persisted, in a
private immutable artifact. The Ledger contains identity, validity and artifact
references, never the bearer token or verifier. Revocation is a guarded Ledger
event that can participate in the same CAS transaction as an approval decision.
The host account, private filesystem, Ledger and UTC clock remain trusted.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import re
import secrets
from uuid import UUID, uuid4

from aetheros.delivery import DeliveryArtifactStore
from aetheros.ledger import EventAppend, GENESIS_HASH, SQLiteEventStore

from .models import ApprovalError, AuthenticatedPrincipal, CredentialGrant

MAX_TTL_SECONDS = 24 * 60 * 60
_IDENTITY = re.compile(r"[A-Za-z0-9][A-Za-z0-9:._@/-]{0,127}\Z")
_TOKEN = re.compile(r"aos1\.([0-9a-f-]{36})\.([A-Za-z0-9_-]{43})\Z")
_HEX = re.compile(r"[0-9a-f]{64}\Z")
_ISSUED = "approval.credential_issued"
_REVOKED = "approval.credential_revoked"
_META_FIELDS = {"version", "credential_id", "owner_id", "issued_at", "expires_at",
                "artifact_digest"}
_PRIVATE_FIELDS = {"version", "credential_id", "owner_id", "issued_at", "expires_at",
                   "token_sha256"}


def _identity(value: str) -> str:
    if type(value) is not str or _IDENTITY.fullmatch(value) is None:
        raise ValueError("principal must be a bounded host identity")
    return value


def _credential_id(value: str) -> str:
    try:
        if type(value) is not str or str(UUID(value)) != value:
            raise ValueError
    except (ValueError, AttributeError, TypeError):
        raise ValueError("credential_id must be a canonical UUID") from None
    return value


def _parse_time(value: str) -> datetime:
    if type(value) is not str:
        raise ValueError("invalid credential timestamp")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0) or parsed.isoformat() != value:
        raise ValueError("invalid credential timestamp")
    return parsed


class ApprovalCredentials:
    """Credential issuance/revocation is a trusted-host API, never an HTTP route."""

    def __init__(
        self, store: SQLiteEventStore, artifacts: DeliveryArtifactStore, *,
        actor_id: str = "aetheros:credential-admin", clock=None,
    ) -> None:
        if not isinstance(store, SQLiteEventStore) or not isinstance(artifacts, DeliveryArtifactStore):
            raise TypeError("credentials require a Ledger and private artifact store")
        self.store = store
        self.artifacts = artifacts
        self.actor_id = _identity(actor_id)
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    @staticmethod
    def stream_id(credential_id: str) -> str:
        return "approval-credential:" + _credential_id(credential_id)

    def now(self) -> datetime:
        value = self._clock()
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("credential clock must return an aware datetime")
        return value.astimezone(timezone.utc)

    def issue(self, owner_id: str, *, ttl_seconds: int = 3600) -> CredentialGrant:
        """Provision an opaque, bounded-lifetime credential and return it once."""
        owner_id = _identity(owner_id)
        if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= MAX_TTL_SECONDS:
            raise ValueError("credential lifetime must be between 1 and 86400 seconds")
        issued_at = self.now()
        expires_at = issued_at + timedelta(seconds=ttl_seconds)
        credential_id = str(uuid4())
        token = "aos1." + credential_id + "." + secrets.token_urlsafe(32)
        shared = {
            "version": 1, "credential_id": credential_id, "owner_id": owner_id,
            "issued_at": issued_at.isoformat(), "expires_at": expires_at.isoformat(),
        }
        digest = self.artifacts.save(credential_id, {
            **shared, "token_sha256": hashlib.sha256(token.encode("ascii")).hexdigest(),
        })
        # A failed Ledger commit can leave an unreferenced verifier artifact;
        # it never creates an admitted credential or exposes the token.
        self.store.append_batch([
            EventAppend(self.stream_id(credential_id), _ISSUED, self.actor_id,
                        {**shared, "artifact_digest": digest}),
        ], expected_heads={self.stream_id(credential_id): GENESIS_HASH})
        return CredentialGrant(credential_id, owner_id, expires_at, token)

    def _read(self, credential_id: str):
        stream = self.stream_id(credential_id)
        events = self.store.verify_stream(stream)
        if not events or len(events) > 2:
            raise ValueError("invalid credential history")
        first = events[0]
        meta = dict(first.payload)
        if (
            first.event_type != _ISSUED or set(meta) != _META_FIELDS
            or type(meta["version"]) is not int or meta["version"] != 1
            or meta["credential_id"] != credential_id
            or type(meta["artifact_digest"]) is not str
            or _HEX.fullmatch(meta["artifact_digest"]) is None
        ):
            raise ValueError("invalid credential admission")
        _identity(meta["owner_id"])
        _identity(first.actor_id)
        issued_at, expires_at = _parse_time(meta["issued_at"]), _parse_time(meta["expires_at"])
        lifetime = (expires_at - issued_at).total_seconds()
        if lifetime < 1 or lifetime > MAX_TTL_SECONDS or not lifetime.is_integer():
            raise ValueError("invalid credential validity")
        revoked = len(events) == 2
        if revoked:
            last = events[-1]
            if (
                last.event_type != _REVOKED
                or dict(last.payload) != {"credential_id": credential_id, "reason": "host_revoked"}
            ):
                raise ValueError("invalid credential revocation")
            _identity(last.actor_id)
        private = self.artifacts.load(credential_id, expected_digest=meta["artifact_digest"]).to_dict()
        if (
            set(private) != _PRIVATE_FIELDS
            or any(private[key] != meta[key] or type(private[key]) is not type(meta[key])
                   for key in _PRIVATE_FIELDS - {"token_sha256"})
            or type(private["token_sha256"]) is not str
            or _HEX.fullmatch(private["token_sha256"]) is None
        ):
            raise ValueError("invalid credential artifact binding")
        return meta, private, events[-1].event_hash, issued_at, expires_at, revoked

    def authenticate(self, token: str) -> AuthenticatedPrincipal:
        """Resolve an HTTP bearer token without revealing which validation failed."""
        try:
            match = _TOKEN.fullmatch(token) if type(token) is str else None
            if match is None:
                raise ValueError("invalid credential")
            credential_id = _credential_id(match.group(1))
            meta, private, head, issued_at, expires_at, revoked = self._read(credential_id)
            candidate = hashlib.sha256(token.encode("ascii")).hexdigest()
            valid_secret = hmac.compare_digest(candidate, private["token_sha256"])
            now = self.now()
            if not valid_secret or revoked or not issued_at <= now < expires_at:
                raise ValueError("invalid credential")
            return AuthenticatedPrincipal(
                meta["owner_id"], credential_id, self.stream_id(credential_id), head, expires_at,
            )
        except Exception:
            raise ApprovalError("authentication_required", 401) from None

    def guard(self, principal: AuthenticatedPrincipal) -> dict[str, str]:
        """Recheck a principal and return the revocation CAS guard for a decision.

        Revocation committed before the final decision transaction invalidates
        this stream head. A decision that commits first stays historical; later
        revocation removes credential access, not an already recorded decision.
        """
        try:
            if not isinstance(principal, AuthenticatedPrincipal):
                raise ValueError("invalid principal")
            meta, _, head, issued_at, expires_at, revoked = self._read(principal.credential_id)
            if (
                revoked or principal.owner_id != meta["owner_id"]
                or principal.stream_id != self.stream_id(principal.credential_id)
                or principal.stream_head != head or principal.expires_at != expires_at
                or not issued_at <= self.now() < expires_at
            ):
                raise ValueError("invalid principal snapshot")
            return {principal.stream_id: head}
        except Exception:
            raise ApprovalError("authentication_required", 401) from None

    def revoke(self, credential_id: str) -> None:
        """Durably revoke one credential; no HTTP endpoint grants this authority."""
        try:
            _, _, head, _, _, revoked = self._read(credential_id)
        except Exception:
            raise ApprovalError("credential_not_found", 404) from None
        if revoked:
            return
        self.store.append_batch([
            EventAppend(self.stream_id(credential_id), _REVOKED, self.actor_id,
                        {"credential_id": credential_id, "reason": "host_revoked"}),
        ], expected_heads={self.stream_id(credential_id): head})
