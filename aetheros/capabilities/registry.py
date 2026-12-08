"""Exact-digest trust and session capability pinning."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from .manifest import CapabilityManifest
from aetheros.security.approval import ApprovalRequest, ApprovalStatus


class CapabilityAdmissionError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class TrustRecord:
    plugin_id: str
    version: str
    manifest_digest: str
    reviewed_by: str
    approved: bool


@dataclass(frozen=True, slots=True)
class CapabilityPin:
    session_id: str
    plugin_id: str
    version: str
    manifest_digest: str


@dataclass(frozen=True, slots=True)
class CapabilitySnapshot:
    """An exact admission read and the Ledger heads needed to consume it.

    Legacy in-memory admission has no durable binding or owner assertion. A
    durable implementation supplies both and returns immutable read guards.
    The snapshot itself never issues execution authority.
    """

    pin: CapabilityPin
    expected_heads: Mapping[str, str]
    binding_digest: str | None
    owner_id: str | None

    def __post_init__(self) -> None:
        if not isinstance(self.pin, CapabilityPin) or not isinstance(self.expected_heads, Mapping):
            raise TypeError("capability snapshots require a pin and stream-head mapping")
        heads = dict(self.expected_heads)
        if any(
            not isinstance(stream, str) or not stream.strip()
            or type(head) is not str or len(head) != 64
            or any(char not in "0123456789abcdef" for char in head)
            for stream, head in heads.items()
        ):
            raise ValueError("invalid capability admission stream guards")
        if self.binding_digest is None:
            if heads or self.owner_id is not None:
                raise ValueError("unbound admission cannot assert durable owner or guards")
        elif (
            type(self.binding_digest) is not str or len(self.binding_digest) != 64
            or any(char not in "0123456789abcdef" for char in self.binding_digest)
            or not heads or type(self.owner_id) is not str or not self.owner_id.strip()
        ):
            raise ValueError("durable admission requires exact owner, digest and guards")
        object.__setattr__(self, "expected_heads", MappingProxyType(heads))


class CapabilityRegistry:
    """Legacy host-provisioned in-memory trust and session pins.

    DurableCapabilityRegistry supplies the separately persisted admission path.
    Existing callers retain this deliberately unbound compatibility behavior.
    """

    durable = False

    def __init__(self) -> None:
        self._trust: dict[tuple[str, str], TrustRecord] = {}
        self._pins: dict[tuple[str, str], CapabilityPin] = {}

    def review(self, manifest: CapabilityManifest, *, approval: ApprovalRequest) -> TrustRecord:
        expected_digest = f"sha256:{manifest.digest}"
        if approval.status is ApprovalStatus.PENDING or approval.action_digest != expected_digest:
            raise CapabilityAdmissionError("review decision must be final and bound to the exact manifest digest")
        if not approval.decided_by:
            raise CapabilityAdmissionError("review decision is missing a decision actor")
        record = TrustRecord(
            plugin_id=manifest.plugin_id,
            version=manifest.version,
            manifest_digest=manifest.digest,
            reviewed_by=approval.decided_by,
            approved=approval.status is ApprovalStatus.APPROVED,
        )
        self._trust[(manifest.plugin_id, manifest.digest)] = record
        return record

    def pin(self, session_id: str, manifest: CapabilityManifest) -> CapabilityPin:
        if not session_id.strip():
            raise ValueError("session_id must be non-empty")
        trust = self._trust.get((manifest.plugin_id, manifest.digest))
        if trust is None or not trust.approved:
            raise CapabilityAdmissionError("exact manifest digest has not been approved")
        key = (session_id, manifest.plugin_id)
        existing = self._pins.get(key)
        if existing is not None and existing.manifest_digest != manifest.digest:
            raise CapabilityAdmissionError("session is pinned to another manifest; explicit migration is required")
        pin = CapabilityPin(session_id, manifest.plugin_id, manifest.version, manifest.digest)
        self._pins[key] = pin
        return pin

    def get_pin(self, session_id: str, plugin_id: str) -> CapabilityPin | None:
        return self._pins.get((session_id, plugin_id))

    def require_pin(self, session_id: str, plugin_id: str) -> CapabilityPin:
        """Require the session's exact pin to still have an approved trust record.

        Recheck this at dispatch, not just at installation: a later denied review
        revokes admission even if a historical session pin still exists.
        """
        pin = self.get_pin(session_id, plugin_id)
        if pin is None:
            raise CapabilityAdmissionError("session has no capability pin")
        trust = self._trust.get((plugin_id, pin.manifest_digest))
        if trust is None or not trust.approved or trust.version != pin.version:
            raise CapabilityAdmissionError("pinned capability is no longer approved")
        return pin

    def admission_snapshot(
        self, session_id: str, plugin_id: str, *, owner_id: str,
    ) -> CapabilitySnapshot:
        """Return the legacy pin without claiming owner-authenticated persistence."""
        return CapabilitySnapshot(self.require_pin(session_id, plugin_id), {}, None, None)

    def migrate_pin(
        self, session_id: str, manifest: CapabilityManifest, *, approval: ApprovalRequest,
    ) -> CapabilityPin:
        expected_digest = f"sha256:{manifest.digest}"
        if approval.status is not ApprovalStatus.APPROVED or approval.action_digest != expected_digest:
            raise CapabilityAdmissionError("pin migration requires approval bound to the new manifest digest")
        if not approval.decided_by:
            raise CapabilityAdmissionError("migration approval is missing a decision actor")
        trust = self._trust.get((manifest.plugin_id, manifest.digest))
        if trust is None or not trust.approved:
            raise CapabilityAdmissionError("new manifest digest has not been approved")
        key = (session_id, manifest.plugin_id)
        if key not in self._pins:
            raise CapabilityAdmissionError("there is no existing session pin to migrate")
        pin = CapabilityPin(session_id, manifest.plugin_id, manifest.version, manifest.digest)
        self._pins[key] = pin
        return pin
