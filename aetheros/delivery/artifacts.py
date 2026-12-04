"""Immutable private JSON artifacts for approved delivery plans.

Content may include source code and PR text. It stays outside the Event Ledger
and is stored as plaintext in a private host directory. The trusted host must
provide encrypted storage and its own retention policy. This is not a sandbox
against a malicious process with the same filesystem authority.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from typing import Any
from uuid import UUID, uuid4

from aetheros.effects.gateway import content_digest
from aetheros.ledger.models import canonical_json, freeze_json
from aetheros.tasks.workspace_review_store import (
    WorkspaceReviewArtifactError, WorkspaceReviewStore, _unique_object,
)

MAX_ARTIFACT_BYTES = 2 * 1024 * 1024
_HEX = re.compile(r"[0-9a-f]{64}\Z")
_FIELDS = {"version", "run_id", "payload", "payload_digest"}


class DeliveryArtifactError(RuntimeError):
    """A delivery artifact is unsafe, corrupt, missing, or unconfirmed."""


def _run_id(value: str) -> str:
    try:
        if type(value) is not str or str(UUID(value)) != value:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise ValueError("run_id must be a canonical UUID") from None
    return value


def _reject_constant(value: str) -> None:
    raise ValueError("non-finite JSON is not permitted")


@dataclass(frozen=True, slots=True)
class DeliveryArtifact:
    payload: Mapping[str, Any]
    digest: str

    def __post_init__(self) -> None:
        if not isinstance(self.payload, Mapping):
            raise DeliveryArtifactError("artifact payload must be an object")
        if type(self.digest) is not str or _HEX.fullmatch(self.digest) is None:
            raise DeliveryArtifactError("invalid artifact digest")
        try:
            detached = json.loads(canonical_json(self.payload))
            object.__setattr__(self, "payload", freeze_json(detached))
        except (ValueError, TypeError, RecursionError):
            raise DeliveryArtifactError("invalid artifact payload") from None

    def to_dict(self) -> dict[str, Any]:
        """Return a detached data-only copy, including nested collections."""
        return json.loads(canonical_json(self.payload))


class DeliveryArtifactStore:
    """Publish one immutable payload per run under a pinned private directory.

    The shared review-store directory implementation checks ownership, mode,
    no-follow ancestors, cooperative directory locks, and original inode. The
    delivery envelope has its own bounded I/O and schema. Consumers must validate
    their plan schema after loading; this store validates integrity and binding.
    """

    def __init__(self, root: Path | str) -> None:
        try:
            self._directory_store = WorkspaceReviewStore(root)
        except WorkspaceReviewArtifactError:
            raise DeliveryArtifactError("artifact root must be a private real directory") from None

    @property
    def root(self) -> Path:
        return self._directory_store.root

    @contextmanager
    def _directory(self, *, write: bool = False):
        try:
            with self._directory_store._directory(write=write) as directory:
                yield directory
        except (OSError, WorkspaceReviewArtifactError):
            raise DeliveryArtifactError("artifact filesystem operation failed") from None

    @staticmethod
    def _read(directory: int, name: str, *, sync: bool = False) -> bytes:
        descriptor = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
            dir_fd=directory,
        )
        try:
            before = os.fstat(descriptor)
            if (
                not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
                or stat.S_IMODE(before.st_mode) != 0o600 or before.st_uid != os.geteuid()
                or before.st_size > MAX_ARTIFACT_BYTES
            ):
                raise DeliveryArtifactError("unsafe artifact file")
            parts, total = [], 0
            while chunk := os.read(descriptor, min(65536, MAX_ARTIFACT_BYTES + 1 - total)):
                parts.append(chunk)
                total += len(chunk)
                if total > MAX_ARTIFACT_BYTES:
                    raise DeliveryArtifactError("artifact exceeds size limit")
            after = os.fstat(descriptor)
            if (
                (before.st_dev, before.st_ino, before.st_mode, before.st_uid,
                 before.st_nlink, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                != (after.st_dev, after.st_ino, after.st_mode, after.st_uid,
                    after.st_nlink, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
                or total != before.st_size
            ):
                raise DeliveryArtifactError("artifact changed during read")
            if sync:
                os.fsync(descriptor)
            return b"".join(parts)
        finally:
            os.close(descriptor)

    @staticmethod
    def _decode(raw: bytes, run_id: str) -> DeliveryArtifact:
        try:
            envelope = json.loads(
                raw, object_pairs_hook=_unique_object, parse_constant=_reject_constant,
            )
            if (
                not isinstance(envelope, dict) or set(envelope) != _FIELDS
                or type(envelope["version"]) is not int or envelope["version"] != 1
                or envelope["run_id"] != run_id
                or not isinstance(envelope["payload"], dict)
                or type(envelope["payload_digest"]) is not str
                or _HEX.fullmatch(envelope["payload_digest"]) is None
                or content_digest(envelope["payload"]) != envelope["payload_digest"]
                or (canonical_json(envelope) + "\n").encode("utf-8") != raw
            ):
                raise ValueError
        except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
            raise DeliveryArtifactError("artifact is corrupt or misbound") from None
        return DeliveryArtifact(envelope["payload"], hashlib.sha256(raw).hexdigest())

    @staticmethod
    def _encode(run_id: str, payload: Mapping[str, Any]) -> bytes:
        if not isinstance(payload, Mapping):
            raise DeliveryArtifactError("artifact payload must be an object")
        try:
            # Capture caller-owned mutable collections once before hashing them.
            detached = json.loads(canonical_json(payload))
            raw = (canonical_json({
                "version": 1, "run_id": run_id, "payload": detached,
                "payload_digest": content_digest(detached),
            }) + "\n").encode("utf-8")
        except (ValueError, TypeError, UnicodeError, RecursionError):
            raise DeliveryArtifactError("invalid artifact payload") from None
        if len(raw) > MAX_ARTIFACT_BYTES:
            raise DeliveryArtifactError("artifact exceeds size limit")
        return raw

    def save(self, run_id: str, payload: Mapping[str, Any]) -> str:
        """Durably publish, or resync an identical previously published record."""
        _run_id(run_id)
        raw = self._encode(run_id, payload)
        name = run_id + ".json"
        with self._directory(write=True) as directory:
            try:
                existing = self._read(directory, name, sync=True)
            except FileNotFoundError:
                existing = None
            if existing is not None:
                self._decode(existing, run_id)
                if existing != raw:
                    raise DeliveryArtifactError("delivery artifact is immutable")
                os.fsync(directory)
                return hashlib.sha256(raw).hexdigest()
            temporary = f".{run_id}.{uuid4()}.tmp"
            descriptor = None
            try:
                descriptor = os.open(
                    temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                    0o600, dir_fd=directory,
                )
                os.fchmod(descriptor, 0o600)
                remaining = memoryview(raw)
                while remaining:
                    written = os.write(descriptor, remaining)
                    if written <= 0:
                        raise DeliveryArtifactError("artifact write made no progress")
                    remaining = remaining[written:]
                os.fsync(descriptor)
                os.close(descriptor)
                descriptor = None
                os.link(
                    temporary, name, src_dir_fd=directory, dst_dir_fd=directory,
                    follow_symlinks=False,
                )
                os.unlink(temporary, dir_fd=directory)
                os.fsync(directory)
            finally:
                if descriptor is not None:
                    os.close(descriptor)
                try:
                    os.unlink(temporary, dir_fd=directory)
                except FileNotFoundError:
                    pass
        return hashlib.sha256(raw).hexdigest()

    def load(self, run_id: str, *, expected_digest: str | None = None) -> DeliveryArtifact:
        _run_id(run_id)
        if expected_digest is not None and (
            type(expected_digest) is not str or _HEX.fullmatch(expected_digest) is None
        ):
            raise DeliveryArtifactError("invalid expected artifact digest")
        with self._directory() as directory:
            try:
                raw = self._read(directory, run_id + ".json")
            except FileNotFoundError:
                raise DeliveryArtifactError("delivery artifact is missing") from None
        artifact = self._decode(raw, run_id)
        if expected_digest is not None and artifact.digest != expected_digest:
            raise DeliveryArtifactError("delivery artifact does not match the ledger")
        return artifact
