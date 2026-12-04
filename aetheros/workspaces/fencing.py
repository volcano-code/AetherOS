"""Durable, per-effect revocation gates for cooperative workspace workers.

A fence token is a correlation descriptor, not an approval or execution permit.
The host records the descriptor before activating its gate. A revocation takes
exactly the workspace root lock held by a writer; only a successful, synced
revocation proves that a cooperating old worker cannot subsequently replace a
file. Lease expiry by itself proves no such thing.

The host and worker run as trusted processes under one service account. This is
not an OS sandbox against a process with the same filesystem permissions.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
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

try:
    import fcntl
except ImportError:
    fcntl = None

from aetheros.ledger.models import canonical_json
from aetheros.workspaces.files import WorkspaceSpec, _open_absolute_directory

MAX_FENCE_BYTES = 16 * 1024
_HEX = re.compile(r"[0-9a-f]{64}\Z")


class WorkspaceFenceError(RuntimeError):
    """The exact fence cannot be safely activated, verified or revoked."""


class WorkspaceFenceBusy(WorkspaceFenceError):
    """The writer's workspace lock is busy; no fencing completion is claimed."""


def _uuid(value: Any, label: str) -> None:
    try:
        valid = type(value) is str and str(UUID(value)) == value
    except (ValueError, TypeError, AttributeError):
        valid = False
    if not valid:
        raise ValueError(f"{label} must be a canonical UUID")


def _digest(value: Any, label: str) -> None:
    if type(value) is not str or _HEX.fullmatch(value) is None:
        raise ValueError(f"{label} must be a lowercase SHA-256 digest")


@dataclass(frozen=True, slots=True)
class WorkspaceFenceToken:
    root: Path
    root_device: int
    root_inode: int
    effect_id: str
    action_digest: str
    arguments_digest: str
    workspace_digest: str
    owner_id: str
    epoch: int
    nonce: str

    def __post_init__(self) -> None:
        if not isinstance(self.root, (str, Path)):
            raise TypeError("fence root must be a path")
        root = Path(self.root)
        if not root.is_absolute() or ".." in root.parts or len(str(root)) > 4096:
            raise ValueError("fence root must be a bounded absolute path without traversal")
        if any(ord(char) < 32 or ord(char) == 127 for char in str(root)):
            raise ValueError("fence root must not contain control characters")
        object.__setattr__(self, "root", root)
        for label, value, minimum in (
            ("root_device", self.root_device, 0), ("root_inode", self.root_inode, 1),
            ("epoch", self.epoch, 1),
        ):
            if type(value) is not int or value < minimum:
                raise ValueError(f"{label} must be an integer >= {minimum}")
        for label in ("effect_id", "owner_id", "nonce"):
            _uuid(getattr(self, label), label)
        if type(self.action_digest) is not str or not self.action_digest.startswith("sha256:"):
            raise ValueError("action_digest must have a SHA-256 prefix")
        _digest(self.action_digest.removeprefix("sha256:"), "action_digest")
        _digest(self.arguments_digest, "arguments_digest")
        _digest(self.workspace_digest, "workspace_digest")

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": 1, "root": str(self.root), "root_device": self.root_device,
            "root_inode": self.root_inode, "effect_id": self.effect_id,
            "action_digest": self.action_digest, "arguments_digest": self.arguments_digest,
            "workspace_digest": self.workspace_digest, "owner_id": self.owner_id,
            "epoch": self.epoch, "nonce": self.nonce,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> WorkspaceFenceToken:
        keys = {
            "version", "root", "root_device", "root_inode", "effect_id", "action_digest",
            "arguments_digest", "workspace_digest", "owner_id", "epoch", "nonce",
        }
        if not isinstance(value, Mapping) or set(value) != keys:
            raise ValueError("invalid fence descriptor fields")
        if type(value["version"]) is not int or value["version"] != 1:
            raise ValueError("unsupported fence descriptor version")
        if type(value["root"]) is not str:
            raise ValueError("fence descriptor root must be a string")
        result = cls(**{key: item for key, item in value.items() if key != "version"})
        if canonical_json(result.to_dict()) != canonical_json(value):
            raise ValueError("fence descriptor must be canonical")
        return result

    @property
    def digest(self) -> str:
        return hashlib.sha256(canonical_json(self.to_dict()).encode("utf-8")).hexdigest()


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate fence JSON field")
        result[key] = value
    return result


def _invalid_constant(_):
    raise ValueError("non-finite fence JSON value")


def _create_directory(path: Path) -> int:
    """Create missing ancestors without following links and sync parent entries."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    descriptor = os.open("/", flags)
    try:
        for component in path.parts[1:]:
            try:
                os.mkdir(component, mode=0o700, dir_fd=descriptor)
                os.fsync(descriptor)
            except FileExistsError:
                pass
            child = os.open(component, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


class WorkspaceFenceStore:
    """One permanent active-or-revoked gate per effect; revoked gates never rearm."""

    def __init__(self, root: Path | str) -> None:
        self._require_posix()
        path = Path(root).expanduser().absolute()
        if ".." in path.parts:
            raise ValueError("fence root cannot contain traversal")
        try:
            descriptor = _create_directory(path)
            try:
                info = os.fstat(descriptor)
                self._check_private_directory(info)
            finally:
                os.close(descriptor)
        except OSError:
            raise WorkspaceFenceError("fence root is unavailable or unsafe") from None
        self.root = path
        self._root_identity = (info.st_dev, info.st_ino)

    @staticmethod
    def _require_posix() -> None:
        if os.name != "posix" or fcntl is None or not hasattr(os, "O_NOFOLLOW"):
            raise NotImplementedError("workspace fencing requires POSIX directory locks")

    @classmethod
    def from_token(cls, token: WorkspaceFenceToken) -> WorkspaceFenceStore:
        """Open an original root identity without creating or repinning anything."""
        cls._require_posix()
        if not isinstance(token, WorkspaceFenceToken):
            raise TypeError("a typed fence descriptor is required")
        result = object.__new__(cls)
        result.root = token.root
        result._root_identity = (token.root_device, token.root_inode)
        with result._directory():
            pass
        return result

    @staticmethod
    def _check_private_directory(info: os.stat_result) -> None:
        if (
            not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o700
            or info.st_uid != os.geteuid()
        ):
            raise WorkspaceFenceError("fence directory ownership or permissions are unsafe")

    def _check_root(self, descriptor: int) -> None:
        info = os.fstat(descriptor)
        self._check_private_directory(info)
        if (info.st_dev, info.st_ino) != self._root_identity:
            raise WorkspaceFenceError("fence directory identity changed")

    def _check_root_path(self) -> None:
        descriptor = _open_absolute_directory(self.root)
        try:
            self._check_root(descriptor)
        finally:
            os.close(descriptor)

    @contextmanager
    def _directory(self, *, write: bool = False) -> Iterator[int]:
        descriptor = None
        try:
            descriptor = _open_absolute_directory(self.root)
            self._check_root(descriptor)
            fcntl.flock(descriptor, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
            self._check_root(descriptor)
            self._check_root_path()
            yield descriptor
            self._check_root_path()
        except OSError:
            raise WorkspaceFenceError("fence filesystem operation was not confirmed") from None
        finally:
            if descriptor is not None:
                os.close(descriptor)

    @staticmethod
    def _check_workspace_path(workspace: WorkspaceSpec) -> None:
        descriptor = _open_absolute_directory(workspace.root)
        try:
            info = os.fstat(descriptor)
            if (info.st_dev, info.st_ino) != (workspace.root_device, workspace.root_inode):
                raise WorkspaceFenceError("workspace path no longer names its original directory")
        finally:
            os.close(descriptor)

    @staticmethod
    @contextmanager
    def _workspace_lock(workspace: WorkspaceSpec) -> Iterator[None]:
        descriptor = None
        try:
            descriptor = _open_absolute_directory(workspace.root)
            info = os.fstat(descriptor)
            if (info.st_dev, info.st_ino) != (workspace.root_device, workspace.root_inode):
                raise WorkspaceFenceError("workspace identity changed before fencing")
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise WorkspaceFenceBusy("workspace writer is still holding its lock") from None
            WorkspaceFenceStore._check_workspace_path(workspace)
            yield
            WorkspaceFenceStore._check_workspace_path(workspace)
        except OSError:
            raise WorkspaceFenceError("workspace could not be safely locked for fencing") from None
        finally:
            if descriptor is not None:
                os.close(descriptor)

    def _validate_binding(self, token: WorkspaceFenceToken, workspace: WorkspaceSpec) -> None:
        if not isinstance(token, WorkspaceFenceToken) or not isinstance(workspace, WorkspaceSpec):
            raise TypeError("typed fence and workspace descriptors are required")
        if (
            token.root != self.root
            or (token.root_device, token.root_inode) != self._root_identity
            or token.workspace_digest != workspace.digest
        ):
            raise WorkspaceFenceError("fence does not match the original store and workspace")
        if self.root == workspace.root or workspace.root in self.root.parents:
            raise WorkspaceFenceError("fence store must be outside the writable workspace")

    def new_token(
        self,
        workspace: WorkspaceSpec,
        *,
        effect_id: str,
        action_digest: str,
        arguments_digest: str,
        owner_id: str,
        epoch: int,
    ) -> WorkspaceFenceToken:
        """Construct a descriptor only; the missing gate grants no write ability."""
        token = WorkspaceFenceToken(
            self.root, *self._root_identity, effect_id, action_digest, arguments_digest,
            workspace.digest, owner_id, epoch, str(uuid4()),
        )
        self._validate_binding(token, workspace)
        with self._directory():
            pass
        return token

    @staticmethod
    def _encode(token: WorkspaceFenceToken, status: str) -> bytes:
        payload = {"version": 1, "token": token.to_dict(), "status": status}
        raw = (canonical_json({
            "payload": payload,
            "payload_digest": hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest(),
        }) + "\n").encode("utf-8")
        if len(raw) > MAX_FENCE_BYTES:
            raise WorkspaceFenceError("fence record exceeds size limit")
        return raw

    @staticmethod
    def _read(directory: int, token: WorkspaceFenceToken, *, sync: bool = False) -> tuple[str, str]:
        descriptor = os.open(
            token.effect_id + ".json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
            dir_fd=directory,
        )
        try:
            info = os.fstat(descriptor)
            if (
                not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_nlink != 1 or info.st_uid != os.geteuid()
                or info.st_size > MAX_FENCE_BYTES
            ):
                raise WorkspaceFenceError("fence record type, permissions or size are unsafe")
            chunks = []
            remaining = MAX_FENCE_BYTES + 1
            while remaining:
                chunk = os.read(descriptor, min(4096, remaining))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            raw = b"".join(chunks)
            current = os.fstat(descriptor)
            if (
                len(raw) > MAX_FENCE_BYTES or current.st_size != len(raw)
                or (current.st_mtime_ns, current.st_ctime_ns) != (info.st_mtime_ns, info.st_ctime_ns)
            ):
                raise WorkspaceFenceError("fence record changed or exceeded size limit")
            try:
                envelope = json.loads(
                    raw.decode("utf-8"), object_pairs_hook=_unique_object,
                    parse_constant=_invalid_constant,
                )
                if type(envelope) is not dict or set(envelope) != {"payload", "payload_digest"}:
                    raise ValueError("invalid fence envelope")
                payload = envelope["payload"]
                if (
                    type(payload) is not dict or set(payload) != {"version", "token", "status"}
                    or type(payload["version"]) is not int or payload["version"] != 1
                    or payload["status"] not in {"active", "revoked"}
                    or WorkspaceFenceToken.from_dict(payload["token"]) != token
                    or raw != WorkspaceFenceStore._encode(token, payload["status"])
                ):
                    raise ValueError("fence record does not match the exact descriptor")
            except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
                raise WorkspaceFenceError("fence record integrity or identity failed") from None
            if sync:
                os.fsync(descriptor)
            return payload["status"], hashlib.sha256(raw).hexdigest()
        finally:
            os.close(descriptor)

    @staticmethod
    def _publish(directory: int, token: WorkspaceFenceToken, status: str) -> str:
        raw = WorkspaceFenceStore._encode(token, status)
        temporary = ".fence-" + uuid4().hex + ".tmp"
        descriptor = None
        created = False
        try:
            descriptor = os.open(
                temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o600, dir_fd=directory,
            )
            created = True
            os.fchmod(descriptor, 0o600)
            remaining = memoryview(raw)
            while remaining:
                count = os.write(descriptor, remaining)
                if count <= 0:
                    raise OSError("fence write made no progress")
                remaining = remaining[count:]
            os.fsync(descriptor)
            os.rename(temporary, token.effect_id + ".json", src_dir_fd=directory, dst_dir_fd=directory)
            os.fsync(directory)
            return hashlib.sha256(raw).hexdigest()
        finally:
            if descriptor is not None:
                os.close(descriptor)
            if created:
                try:
                    os.unlink(temporary, dir_fd=directory)
                except FileNotFoundError:
                    pass

    def issue(self, token: WorkspaceFenceToken, workspace: WorkspaceSpec) -> str:
        """Activate only this previously recorded descriptor; never rearm revocation."""
        self._validate_binding(token, workspace)
        with self._workspace_lock(workspace), self._directory(write=True) as directory:
            try:
                status, digest = self._read(directory, token, sync=True)
            except FileNotFoundError:
                return self._publish(directory, token, "active")
            if status != "active":
                raise WorkspaceFenceError("revoked effects cannot be activated again")
            os.fsync(directory)
            return digest

    def revoke(self, token: WorkspaceFenceToken, workspace: WorkspaceSpec) -> str:
        """Sync a permanent tombstone even when an old parent has not issued yet.

        A busy workspace is an unconfirmed fence, not a successful revocation.
        A returned digest means the tombstone was fsynced under the writer lock.
        """
        self._validate_binding(token, workspace)
        with self._workspace_lock(workspace), self._directory(write=True) as directory:
            try:
                status, digest = self._read(directory, token, sync=True)
            except FileNotFoundError:
                status = None
            if status == "revoked":
                os.fsync(directory)
                return digest
            return self._publish(directory, token, "revoked")

    def assert_live(
        self, token: WorkspaceFenceToken, workspace: WorkspaceSpec, *, arguments_digest: str,
    ) -> None:
        """Check before rename while the caller holds its original workspace lock.

        This method does not acquire or release the workspace lock. The worker
        must hold it continuously from this check through the target replacement;
        otherwise a successful check cannot exclude a subsequent revocation.
        """
        self._validate_binding(token, workspace)
        if token.arguments_digest != arguments_digest:
            raise WorkspaceFenceError("fence does not match the exact worker arguments")
        with self._directory() as directory:
            try:
                status, _ = self._read(directory, token)
            except FileNotFoundError:
                raise WorkspaceFenceError("fence gate was never activated") from None
            if status != "active":
                raise WorkspaceFenceError("worker effect has been permanently fenced")

    def revocation_digest(self, token: WorkspaceFenceToken, workspace: WorkspaceSpec) -> str:
        """Read exact permanent revocation evidence without creating or rearming.

        Sync the existing record and directory before acknowledging its digest:
        an earlier revoker may have exited after rename but before directory
        fsync. No file contents, token identity or state are changed here.
        """
        self._validate_binding(token, workspace)
        with self._directory() as directory:
            try:
                status, digest = self._read(directory, token, sync=True)
            except FileNotFoundError:
                raise WorkspaceFenceError("fence revocation evidence is missing") from None
            if status != "revoked":
                raise WorkspaceFenceError("worker effect has not been permanently fenced")
            os.fsync(directory)
            return digest
