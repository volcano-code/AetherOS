"""Private atomic persistence for exact workspace reviews.

Artifacts are plaintext: use an encrypted, service-account-only host volume.
Directory descriptors and cooperative locks protect cooperating store instances;
this is not a sandbox against a hostile process with the same filesystem access.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

try:
    import fcntl
except ImportError:  # Deliberately unavailable without POSIX directory locks.
    fcntl = None

from aetheros.effects.gateway import DispatchScope, PreparedDispatch, ToolIdentity, content_digest
from aetheros.ledger.models import canonical_json
from aetheros.workspaces.files import (
    WORKSPACE_SCHEMA,
    WORKSPACE_TOOL_NAME,
    WorkspaceEdit,
    WorkspacePreview,
    WorkspaceSpec,
    validate_workspace_arguments,
)

if TYPE_CHECKING:
    from aetheros.tasks.workspace import WorkspaceTaskProposal

LIMIT = 128 * 1024
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_PAYLOAD_FIELDS = {
    "version", "effect_id", "action_digest", "scope", "tool", "arguments", "expires_at", "preview",
}
_PREVIEW_FIELDS = {"edit", "unified_diff", "before_digest", "after_digest", "workspace_digest"}


class WorkspaceReviewArtifactError(RuntimeError):
    """Unsafe, corrupt, missing, or conflicting review artifact."""


@dataclass(frozen=True, slots=True)
class WorkspaceReviewArtifact:
    """One verified read; the digest covers exactly the returned proposal bytes."""

    proposal: WorkspaceTaskProposal
    workspace: WorkspaceSpec | None
    digest: str


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key")
        result[key] = value
    return result


def _invalid_constant(value: str) -> None:
    raise ValueError("non-finite JSON value")


def _open_directory(path: Path, *, create: bool = False) -> int:
    """Walk every ancestor without following symlinks, including during mkdir."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    descriptor = os.open("/", flags)
    try:
        for component in path.parts[1:]:
            if create:
                try:
                    os.mkdir(component, mode=0o700, dir_fd=descriptor)
                except FileExistsError:
                    pass
                else:
                    # Persist the newly created directory entry, including
                    # parent directories created for a fresh store location.
                    os.fsync(descriptor)
            child = os.open(component, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


class WorkspaceReviewStore:
    """Store one immutable review per effect under a pinned private directory.

    New records include the original WorkspaceSpec when supplied. Legacy v1
    records and callers omitting a descriptor can still be inspected, but their
    ``workspace`` is None; a durable restart workflow must reject that absence.
    No deserialization recaptures a workspace directory's current inode.
    """

    def __init__(self, root: Path | str) -> None:
        if os.name != "posix" or fcntl is None or not hasattr(os, "O_NOFOLLOW"):
            raise NotImplementedError("review artifacts require POSIX no-follow directory APIs")
        path = Path(root).expanduser().absolute()
        if ".." in path.parts:
            raise ValueError("review root cannot contain traversal")
        try:
            descriptor = _open_directory(path, create=True)
            try:
                info = os.fstat(descriptor)
                self._check_directory(info)
            finally:
                os.close(descriptor)
        except OSError:
            raise WorkspaceReviewArtifactError("review root must be a private real directory") from None
        self.root = path
        self._root_identity = (info.st_dev, info.st_ino)

    @staticmethod
    def _check_directory(info: os.stat_result) -> None:
        if (
            not stat.S_ISDIR(info.st_mode)
            or stat.S_IMODE(info.st_mode) != 0o700
            or info.st_uid != os.geteuid()
        ):
            raise WorkspaceReviewArtifactError("review root ownership or permissions are unsafe")

    def _check_root(self, descriptor: int) -> None:
        info = os.fstat(descriptor)
        self._check_directory(info)
        if (info.st_dev, info.st_ino) != self._root_identity:
            raise WorkspaceReviewArtifactError("review root identity changed")

    def _check_root_path(self) -> None:
        descriptor = _open_directory(self.root)
        try:
            self._check_root(descriptor)
        finally:
            os.close(descriptor)

    @contextmanager
    def _directory(self, *, write: bool = False) -> Iterator[int]:
        descriptor = None
        try:
            descriptor = _open_directory(self.root)
            self._check_root(descriptor)
            fcntl.flock(descriptor, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
            # Recheck after waiting for a cooperating writer; all operations use
            # this fd even if an external process renames an ancestor meanwhile.
            self._check_root(descriptor)
            self._check_root_path()
            yield descriptor
            self._check_root_path()
        except OSError:
            raise WorkspaceReviewArtifactError("review artifact filesystem operation failed") from None
        finally:
            if descriptor is not None:
                os.close(descriptor)

    @staticmethod
    def _name(effect_id: str) -> str:
        try:
            value = UUID(effect_id)
        except (ValueError, TypeError, AttributeError):
            raise ValueError("effect_id must be a UUID") from None
        if str(value) != effect_id:
            raise ValueError("effect_id must be canonical")
        return effect_id + ".json"

    @staticmethod
    def _encode(proposal: WorkspaceTaskProposal, workspace: WorkspaceSpec | None) -> bytes:
        action, preview = proposal.action, proposal.preview
        payload = {
            "version": 3 if action.admission_digest is not None else 2,
            "effect_id": action.effect_id,
            "action_digest": action.action_digest,
            "scope": asdict(action.scope),
            "tool": asdict(action.tool),
            "arguments": action.copy_arguments(),
            "expires_at": action.expires_at.isoformat(),
            "preview": {
                "edit": preview.edit.to_dict(),
                "unified_diff": preview.unified_diff,
                "before_digest": preview.before_digest,
                "after_digest": preview.after_digest,
                "workspace_digest": preview.workspace_digest,
            },
            "workspace": workspace.to_dict() if workspace is not None else None,
        }
        if action.admission_digest is not None:
            payload["admission_digest"] = action.admission_digest
        envelope = {"payload": payload, "payload_digest": content_digest(payload)}
        raw = (canonical_json(envelope) + "\n").encode("utf-8")
        if len(raw) > LIMIT:
            raise WorkspaceReviewArtifactError("review artifact exceeds 128 KiB")
        return raw

    @staticmethod
    def _read_bytes(directory: int, name: str, *, sync: bool = False) -> bytes:
        descriptor = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=directory,
        )
        try:
            info = os.fstat(descriptor)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_uid != os.geteuid()
            ):
                raise WorkspaceReviewArtifactError("artifact file type, ownership or permissions are unsafe")
            if info.st_size > LIMIT:
                raise WorkspaceReviewArtifactError("artifact exceeds size limit")
            chunks = []
            remaining = LIMIT + 1
            while remaining:
                chunk = os.read(descriptor, min(8192, remaining))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            raw = b"".join(chunks)
            if len(raw) > LIMIT:
                raise WorkspaceReviewArtifactError("artifact exceeds size limit")
            current = os.fstat(descriptor)
            if (
                current.st_size != len(raw)
                or (current.st_mtime_ns, current.st_ctime_ns) != (info.st_mtime_ns, info.st_ctime_ns)
            ):
                raise WorkspaceReviewArtifactError("artifact changed while being read")
            if sync:
                os.fsync(descriptor)
            return raw
        finally:
            os.close(descriptor)

    @staticmethod
    def _decode(raw: bytes, effect_id: str) -> WorkspaceReviewArtifact:
        from aetheros.tasks.workspace import WorkspaceTaskProposal

        try:
            envelope = json.loads(
                raw.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_invalid_constant,
            )
            if type(envelope) is not dict or set(envelope) != {"payload", "payload_digest"}:
                raise ValueError("invalid artifact envelope")
            if raw != (canonical_json(envelope) + "\n").encode("utf-8"):
                raise ValueError("artifact encoding is not canonical")
            payload = envelope["payload"]
            if type(payload) is not dict:
                raise ValueError("invalid artifact payload")
            version = payload.get("version")
            if type(version) is not int or version not in {1, 2, 3}:
                raise ValueError("unsupported artifact version")
            expected = _PAYLOAD_FIELDS | ({"workspace"} if version >= 2 else set())
            if version == 3:
                expected |= {"admission_digest"}
                if type(payload.get("admission_digest")) is not str:
                    raise ValueError("v3 review requires an exact admission binding")
            if set(payload) != expected:
                raise ValueError("invalid artifact payload fields")
            if envelope["payload_digest"] != content_digest(payload) or payload["effect_id"] != effect_id:
                raise ValueError("artifact payload digest or identity mismatch")
            validate_workspace_arguments(payload["arguments"])
            action = PreparedDispatch(
                effect_id, DispatchScope(**payload["scope"]), ToolIdentity(**payload["tool"]),
                payload["arguments"], datetime.fromisoformat(payload["expires_at"]),
                payload.get("admission_digest"),
            )
            if (
                action.action_digest != payload["action_digest"]
                or action.tool.name != WORKSPACE_TOOL_NAME
                or action.tool.schema_digest != content_digest(WORKSPACE_SCHEMA)
            ):
                raise ValueError("artifact action identity mismatch")
            display = payload["preview"]
            if type(display) is not dict or set(display) != _PREVIEW_FIELDS:
                raise ValueError("invalid artifact preview fields")
            if type(display["unified_diff"]) is not str:
                raise ValueError("invalid artifact diff")
            edit = WorkspaceEdit.from_dict(display["edit"])
            preview = WorkspacePreview(
                edit, display["unified_diff"], display["before_digest"], display["after_digest"],
                display["workspace_digest"],
            )
            if (
                preview.before_digest != edit.expected_sha256
                or preview.after_digest != hashlib.sha256(edit.replacement.encode("utf-8")).hexdigest()
                or preview.workspace_digest != action.arguments["workspace_digest"]
                or canonical_json(edit.to_dict()) != canonical_json(action.arguments["edit"])
            ):
                raise ValueError("artifact preview and action differ")
            workspace = None
            if version >= 2 and payload["workspace"] is not None:
                workspace = WorkspaceSpec.from_dict(payload["workspace"])
                if (
                    canonical_json(workspace.to_dict()) != canonical_json(payload["workspace"])
                    or workspace.digest != preview.workspace_digest
                    or workspace.manifest.digest != action.tool.capability_digest
                    or action.scope.profile_id != "workspace:" + workspace.workspace_id
                    or edit.path not in workspace.allowed_paths
                ):
                    raise ValueError("artifact workspace identity mismatch")
            return WorkspaceReviewArtifact(
                WorkspaceTaskProposal(action, preview), workspace, hashlib.sha256(raw).hexdigest(),
            )
        except WorkspaceReviewArtifactError:
            raise
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError, UnicodeError):
            raise WorkspaceReviewArtifactError("review artifact integrity/schema validation failed") from None

    def save(
        self, proposal: WorkspaceTaskProposal, *, workspace: WorkspaceSpec | None = None,
    ) -> str:
        name = self._name(proposal.action.effect_id)
        raw = self._encode(proposal, workspace)
        # Reject inconsistent host data before creating any artifact.
        record = self._decode(raw, proposal.action.effect_id)
        with self._directory(write=True) as directory:
            try:
                existing = self._read_bytes(directory, name, sync=True)
            except FileNotFoundError:
                existing = None
            if existing is not None:
                if existing != raw:
                    raise WorkspaceReviewArtifactError("effect ID already has another artifact")
                # A previous process may have exited after rename, before syncing
                # the directory. Idempotent save must finish that durability step.
                os.fsync(directory)
                return record.digest
            temporary = f".review-{uuid4().hex}.tmp"
            descriptor = None
            created = False
            try:
                descriptor = os.open(
                    temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                    0o600, dir_fd=directory,
                )
                created = True
                os.fchmod(descriptor, 0o600)
                view = memoryview(raw)
                while view:
                    count = os.write(descriptor, view)
                    if count <= 0:
                        raise OSError("artifact write made no progress")
                    view = view[count:]
                os.fsync(descriptor)
                self._check_root_path()
                # All store writers hold this directory's exclusive flock. No
                # hard link is used: a crash cannot leave a published nlink=2
                # artifact that every subsequent reader would reject.
                os.rename(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
                os.fsync(directory)
            finally:
                if descriptor is not None:
                    os.close(descriptor)
                if created:
                    try:
                        os.unlink(temporary, dir_fd=directory)
                    except FileNotFoundError:
                        pass
        return record.digest

    def load_record(
        self, effect_id: str, *, expected_digest: str | None = None,
    ) -> WorkspaceReviewArtifact:
        """Read once and verify against the ledger's digest before returning data."""
        name = self._name(effect_id)
        if expected_digest is not None and (
            type(expected_digest) is not str or _DIGEST.fullmatch(expected_digest) is None
        ):
            raise WorkspaceReviewArtifactError("invalid expected artifact digest")
        with self._directory() as directory:
            try:
                raw = self._read_bytes(directory, name)
            except FileNotFoundError:
                raise WorkspaceReviewArtifactError("review artifact is missing") from None
        digest = hashlib.sha256(raw).hexdigest()
        if expected_digest is not None and digest != expected_digest:
            raise WorkspaceReviewArtifactError("review artifact does not match the ledger digest")
        return self._decode(raw, effect_id)

    def load(self, effect_id: str) -> WorkspaceTaskProposal:
        return self.load_record(effect_id).proposal

    def digest(self, effect_id: str) -> str:
        return self.load_record(effect_id).digest
