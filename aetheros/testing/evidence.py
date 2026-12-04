"""Private immutable evidence for one isolated test attempt.

Output is untrusted plaintext and may contain source or secrets printed by tests.
Only content digests and bounded status metadata belong in the event ledger.
The host account, local filesystem and encrypted backing volume remain trusted.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from typing import Any
from uuid import UUID, uuid4

import fcntl

from aetheros.effects.gateway import content_digest
from aetheros.ledger.models import canonical_json, freeze_json, utc_timestamp
from aetheros.tasks.workspace_review_store import _open_directory, _unique_object
from aetheros.testing.backend import TestBackendResult

# Captured control bytes can expand sixfold when JSON escapes control characters.
MAX_EVIDENCE_BYTES = 8 * 1024 * 1024
_HEX = re.compile(r"[0-9a-f]{64}\Z")
_FIELDS = {
    "version", "run_id", "source_task_id", "source_effect_id", "source_artifact_digest",
    "harness_digest", "workspace_digest", "snapshot_digest", "revision", "backend_digest",
    "action_digest", "backend", "result", "completed_at",
}


class TestEvidenceError(RuntimeError):
    """Evidence is absent, unsafe, inconsistent, or cannot be durably published."""


def canonical_run_id(value: str) -> str:
    if type(value) is not str:
        raise ValueError("run_id must be a canonical UUID")
    try:
        parsed = UUID(value)
    except ValueError:
        raise ValueError("run_id must be a canonical UUID") from None
    if str(parsed) != value:
        raise ValueError("run_id must be a canonical UUID")
    return value


def validate_report(report: Mapping[str, Any]) -> None:
    if not isinstance(report, Mapping) or set(report) != _FIELDS:
        raise TestEvidenceError("invalid evidence fields")
    if type(report["version"]) is not int or report["version"] != 1:
        raise TestEvidenceError("unsupported evidence version")
    canonical_run_id(report["run_id"])
    for key in ("source_task_id", "source_effect_id"):
        value = report[key]
        if (
            type(value) is not str or not value.strip() or len(value) > 256
            or any(ord(char) < 32 for char in value)
        ):
            raise TestEvidenceError("invalid source identity")
    for key in (
        "source_artifact_digest", "harness_digest", "workspace_digest", "snapshot_digest",
        "revision", "backend_digest",
    ):
        if type(report[key]) is not str or _HEX.fullmatch(report[key]) is None:
            raise TestEvidenceError("invalid evidence digest")
    if (
        type(report["action_digest"]) is not str
        or re.fullmatch(r"sha256:[0-9a-f]{64}", report["action_digest"]) is None
        or not isinstance(report["backend"], Mapping)
        or content_digest(report["backend"]) != report["backend_digest"]
    ):
        raise TestEvidenceError("evidence backend or action mismatch")
    try:
        instant = datetime.fromisoformat(report["completed_at"])
        if utc_timestamp(instant) != report["completed_at"]:
            raise ValueError
        result = TestBackendResult.from_dict(report["result"])
    except (ValueError, TypeError, KeyError):
        raise TestEvidenceError("invalid test result evidence") from None
    if (
        result.run_id != report["run_id"]
        or result.image_id != report["backend"].get("image_id")
        or result.backend_digest != report["backend_digest"]
    ):
        raise TestEvidenceError("test result identity does not match evidence")


@dataclass(frozen=True, slots=True)
class TestEvidence:
    report: Mapping[str, Any]
    digest: str

    def to_dict(self) -> dict[str, Any]:
        return json.loads(canonical_json(self.report))


class TestEvidenceStore:
    def __init__(self, root: Path | str) -> None:
        path = Path(root).expanduser().absolute()
        if ".." in path.parts:
            raise ValueError("evidence root cannot contain traversal")
        try:
            descriptor = _open_directory(path, create=True)
            try:
                info = os.fstat(descriptor)
                self._check_permissions(info)
            finally:
                os.close(descriptor)
        except OSError:
            raise TestEvidenceError("evidence root must be a private real directory") from None
        self.root = path
        self._identity = (info.st_dev, info.st_ino)

    @staticmethod
    def _check_permissions(info: os.stat_result) -> None:
        if (
            not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o700
            or info.st_uid != os.geteuid()
        ):
            raise TestEvidenceError("evidence directory ownership or permissions changed")

    def _check(self, descriptor: int) -> None:
        info = os.fstat(descriptor)
        self._check_permissions(info)
        if (info.st_dev, info.st_ino) != self._identity:
            raise TestEvidenceError("evidence directory identity changed")

    @contextmanager
    def _directory(self, *, write: bool = False):
        descriptor = None
        try:
            descriptor = _open_directory(self.root)
            self._check(descriptor)
            fcntl.flock(descriptor, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
            self._check(descriptor)
            current = _open_directory(self.root)
            try:
                self._check(current)
            finally:
                os.close(current)
            yield descriptor
            current = _open_directory(self.root)
            try:
                self._check(current)
            finally:
                os.close(current)
        except OSError:
            raise TestEvidenceError("evidence filesystem operation failed") from None
        finally:
            if descriptor is not None:
                os.close(descriptor)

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
                or before.st_size > MAX_EVIDENCE_BYTES
            ):
                raise TestEvidenceError("unsafe evidence file")
            parts, total = [], 0
            while chunk := os.read(descriptor, min(65536, MAX_EVIDENCE_BYTES + 1 - total)):
                parts.append(chunk)
                total += len(chunk)
                if total > MAX_EVIDENCE_BYTES:
                    raise TestEvidenceError("evidence exceeds size limit")
            after = os.fstat(descriptor)
            if (
                (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns,
                 before.st_ctime_ns)
                != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns,
                    after.st_ctime_ns)
            ):
                raise TestEvidenceError("evidence changed during read")
            if sync:
                os.fsync(descriptor)
            return b"".join(parts)
        finally:
            os.close(descriptor)

    @staticmethod
    def _decode(raw: bytes, run_id: str) -> TestEvidence:
        try:
            envelope = json.loads(raw, object_pairs_hook=_unique_object)
            if not isinstance(envelope, dict) or set(envelope) != {"report", "report_digest"}:
                raise ValueError
            validate_report(envelope["report"])
            if (
                envelope["report"]["run_id"] != run_id
                or content_digest(envelope["report"]) != envelope["report_digest"]
                or (canonical_json(envelope) + "\n").encode("utf-8") != raw
            ):
                raise ValueError
        except (ValueError, TypeError, KeyError, UnicodeError):
            raise TestEvidenceError("evidence is corrupt or misbound") from None
        return TestEvidence(freeze_json(envelope["report"]), hashlib.sha256(raw).hexdigest())

    def save(self, report: Mapping[str, Any]) -> str:
        validate_report(report)
        run_id = canonical_run_id(report["run_id"])
        raw = (canonical_json({
            "report": report, "report_digest": content_digest(report),
        }) + "\n").encode("utf-8")
        if len(raw) > MAX_EVIDENCE_BYTES:
            raise TestEvidenceError("evidence exceeds size limit")
        name = run_id + ".json"
        with self._directory(write=True) as directory:
            try:
                existing = self._read(directory, name, sync=True)
            except FileNotFoundError:
                existing = None
            if existing is not None:
                self._decode(existing, run_id)
                if existing != raw:
                    raise TestEvidenceError("test evidence is immutable")
                os.fsync(directory)
                return hashlib.sha256(raw).hexdigest()
            temporary = f".{run_id}.{uuid4()}.tmp"
            descriptor = None
            try:
                descriptor = os.open(
                    temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600, dir_fd=directory,
                )
                os.fchmod(descriptor, 0o600)
                remaining = memoryview(raw)
                while remaining:
                    written = os.write(descriptor, remaining)
                    if written <= 0:
                        raise TestEvidenceError("evidence write made no progress")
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

    def load(self, run_id: str, *, expected_digest: str | None = None) -> TestEvidence:
        canonical_run_id(run_id)
        if expected_digest is not None and (
            type(expected_digest) is not str or _HEX.fullmatch(expected_digest) is None
        ):
            raise TestEvidenceError("invalid expected evidence digest")
        with self._directory() as directory:
            try:
                raw = self._read(directory, run_id + ".json")
            except FileNotFoundError:
                raise TestEvidenceError("test evidence is missing") from None
        evidence = self._decode(raw, run_id)
        if expected_digest is not None and evidence.digest != expected_digest:
            raise TestEvidenceError("test evidence does not match the ledger")
        return evidence
