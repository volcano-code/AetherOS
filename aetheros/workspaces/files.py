"""Bounded, revision-checked replacement of approved existing text files.

This POSIX backend uses directory descriptors, no-follow opens, an exact host
allowlist and a cooperative workspace lock. It is not an OS sandbox and cannot
make compare-and-replace atomic against a hostile process with the same file
permissions. The host must provide an isolated workspace without untrusted
concurrent writers. No source is executed by this module.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
import difflib
import errno
import hashlib
import os
from pathlib import Path
import re
import stat
from typing import Any, TYPE_CHECKING
from uuid import uuid4

try:
    import fcntl
except ImportError:  # This backend is deliberately unavailable on Windows.
    fcntl = None

from aetheros.capabilities import CapabilityManifest
from aetheros.ledger.models import canonical_json

if TYPE_CHECKING:
    from aetheros.workspaces.fencing import WorkspaceFenceToken

MAX_TEXT_BYTES = 16 * 1024
WORKSPACE_TOOL_NAME = "aetheros_workspace_replace"
WORKSPACE_REJECTION_CODES = frozenset({
    "invalid_arguments", "workspace_mismatch", "path_not_allowed", "workspace_changed",
    "workspace_busy", "unsafe_path", "unsafe_file", "missing_file", "file_unavailable",
    "invalid_text", "file_too_large", "stale_revision",
    "worker_fenced",
})
_COMPONENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


class WorkspaceRejected(ValueError):
    """A known precondition failed before replacing the target file."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _relative_path(value: str) -> str:
    if type(value) is not str or not value or len(value) > 256:
        raise WorkspaceRejected("unsafe_path")
    parts = value.split("/")
    if len(parts) > 16 or any(_COMPONENT.fullmatch(part) is None for part in parts):
        # Includes absolute/traversal paths, backslashes, dotfiles, repeated
        # slashes, control characters and ambiguous Unicode normalization.
        raise WorkspaceRejected("unsafe_path")
    return value


def _text_bytes(value: str) -> bytes:
    if type(value) is not str:
        raise WorkspaceRejected("invalid_text")
    try:
        data = value.encode("utf-8", errors="strict")
    except UnicodeError:
        raise WorkspaceRejected("invalid_text") from None
    if len(data) > MAX_TEXT_BYTES:
        raise WorkspaceRejected("file_too_large")
    if any(ord(char) < 32 and char not in "\t\r\n" for char in value) or "\x7f" in value:
        raise WorkspaceRejected("invalid_text")
    return data


def _spec_fields(
    root: Path, allowed_paths, workspace_id: str, read_only_paths,
) -> tuple[Path, tuple[str, ...], tuple[str, ...]]:
    if type(workspace_id) is not str or not workspace_id.strip() or len(workspace_id) > 128:
        raise ValueError("workspace_id must be a bounded non-empty string")
    if any(ord(char) < 32 for char in workspace_id):
        raise ValueError("workspace_id must not contain control characters")
    if not isinstance(root, (Path, str)):
        raise TypeError("workspace root must be a path")
    root = Path(root).expanduser().absolute()
    if ".." in root.parts:
        raise ValueError("workspace root must not contain parent traversal")
    if type(allowed_paths) not in (list, tuple) or not 1 <= len(allowed_paths) <= 128:
        raise ValueError("workspace requires 1 to 128 explicit file paths")
    paths = tuple(sorted({_relative_path(path) for path in allowed_paths}))
    if type(read_only_paths) not in (list, tuple) or len(allowed_paths) + len(read_only_paths) > 128:
        raise ValueError("workspace scopes require at most 128 explicit file paths in total")
    if not read_only_paths:
        return root, paths, ()
    read_only = tuple(sorted(_relative_path(path) for path in read_only_paths))
    # Reject ambiguous aliases even on case-insensitive POSIX volumes.
    names = {path.lower() for path in paths + read_only}
    if len(names) != len(allowed_paths) + len(read_only) or any(
        str(parent) in names for name in names for parent in Path(name).parents
    ):
        raise ValueError("workspace files must be distinct and cannot be directory ancestors")
    return root, paths, read_only


def _open_absolute_directory(root: Path) -> int:
    if os.name != "posix" or fcntl is None or not hasattr(os, "O_NOFOLLOW"):
        raise NotImplementedError("scoped workspace writes require POSIX no-follow directory APIs")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    descriptor = os.open("/", flags)
    try:
        for component in root.parts[1:]:
            next_descriptor = os.open(component, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = next_descriptor
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


@dataclass(frozen=True, slots=True)
class WorkspaceSpec:
    """Only allowed_paths can be edited. Read-only inputs also enter test snapshots.

    Adding any such inputs changes the descriptor and capability version. Empty
    read-only scope preserves the serialized v1 identity of existing approvals.
    """

    root: Path
    allowed_paths: tuple[str, ...]
    workspace_id: str
    read_only_paths: tuple[str, ...] = ()
    root_device: int = field(init=False)
    root_inode: int = field(init=False)

    def __post_init__(self) -> None:
        root, paths, read_only = _spec_fields(
            self.root, self.allowed_paths, self.workspace_id, self.read_only_paths,
        )
        try:
            descriptor = _open_absolute_directory(root)
        except OSError:
            raise WorkspaceRejected("unsafe_path") from None
        try:
            info = os.fstat(descriptor)
        finally:
            os.close(descriptor)
        object.__setattr__(self, "root", root)
        object.__setattr__(self, "allowed_paths", paths)
        object.__setattr__(self, "read_only_paths", read_only)
        object.__setattr__(self, "root_device", info.st_dev)
        object.__setattr__(self, "root_inode", info.st_ino)

    @property
    def snapshot_paths(self) -> tuple[str, ...]:
        return tuple(sorted(self.allowed_paths + self.read_only_paths))

    def to_dict(self) -> dict[str, Any]:
        result = {
            "version": 2 if self.read_only_paths else 1,
            "root": str(self.root),
            "allowed_paths": list(self.allowed_paths),
            "workspace_id": self.workspace_id,
            "root_device": self.root_device,
            "root_inode": self.root_inode,
        }
        if self.read_only_paths:
            result["read_only_paths"] = list(self.read_only_paths)
        return result

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "WorkspaceSpec":
        expected = {
            "version", "root", "allowed_paths", "workspace_id", "root_device", "root_inode",
        }
        if not isinstance(value, Mapping) or type(value.get("version")) is not int:
            raise ValueError("invalid workspace descriptor")
        if value["version"] == 2:
            expected.add("read_only_paths")
        elif value["version"] != 1:
            raise ValueError("unsupported workspace descriptor version")
        if set(value) != expected:
            raise ValueError("invalid workspace descriptor")
        if type(value["root"]) is not str or not Path(value["root"]).is_absolute():
            raise ValueError("transport workspace root must be absolute")
        for key in ("root_device", "root_inode"):
            if type(value[key]) is not int or value[key] < (1 if key == "root_inode" else 0):
                raise ValueError("invalid expected workspace identity")
        root, paths, read_only = _spec_fields(
            value["root"], value["allowed_paths"], value["workspace_id"],
            value.get("read_only_paths", ()),
        )
        if value["version"] == 2 and (
            not read_only or tuple(value["allowed_paths"]) != paths
            or tuple(value["read_only_paths"]) != read_only
        ):
            raise ValueError("noncanonical workspace scopes")
        # Deliberately bypass __post_init__: deserialization must not approve a
        # replacement directory by capturing its new identity at worker startup.
        result = object.__new__(cls)
        object.__setattr__(result, "root", root)
        object.__setattr__(result, "allowed_paths", paths)
        object.__setattr__(result, "read_only_paths", read_only)
        object.__setattr__(result, "workspace_id", value["workspace_id"])
        object.__setattr__(result, "root_device", value["root_device"])
        object.__setattr__(result, "root_inode", value["root_inode"])
        return result

    @property
    def digest(self) -> str:
        return _sha256(canonical_json(self.to_dict()).encode("utf-8"))

    @property
    def manifest(self) -> CapabilityManifest:
        return CapabilityManifest(
            plugin_id="aetheros.workspace", version="2" if self.read_only_paths else "1",
            filesystem_read=tuple(str(self.root / path) for path in self.snapshot_paths),
            filesystem_write=tuple(str(self.root / path) for path in self.allowed_paths),
        )


@dataclass(frozen=True, slots=True)
class WorkspaceEdit:
    path: str
    expected_sha256: str
    replacement: str

    def __post_init__(self) -> None:
        _relative_path(self.path)
        if type(self.expected_sha256) is not str or _SHA256.fullmatch(self.expected_sha256) is None:
            raise ValueError("expected_sha256 must be a lowercase SHA-256 digest")
        _text_bytes(self.replacement)

    def to_dict(self) -> dict[str, str]:
        return {
            "path": self.path,
            "expected_sha256": self.expected_sha256,
            "replacement": self.replacement,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "WorkspaceEdit":
        if not isinstance(value, Mapping) or set(value) != {"path", "expected_sha256", "replacement"}:
            raise ValueError("invalid workspace edit")
        return cls(value["path"], value["expected_sha256"], value["replacement"])


@dataclass(frozen=True, slots=True)
class WorkspacePreview:
    edit: WorkspaceEdit
    unified_diff: str
    before_digest: str
    after_digest: str
    workspace_digest: str


WORKSPACE_SCHEMA = {
    "name": WORKSPACE_TOOL_NAME,
    "description": "Replace one approved existing text file in an explicit task workspace.",
    "parameters": {
        "type": "object",
        "properties": {
            "workspace_digest": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            "edit": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "maxLength": 256},
                    "expected_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                    "replacement": {"type": "string", "maxLength": MAX_TEXT_BYTES},
                },
                "required": ["path", "expected_sha256", "replacement"],
                "additionalProperties": False,
            },
        },
        "required": ["workspace_digest", "edit"],
        "additionalProperties": False,
    },
}


def validate_workspace_arguments(arguments: Mapping[str, Any]) -> None:
    if not isinstance(arguments, Mapping) or set(arguments) != {"workspace_digest", "edit"}:
        raise ValueError("invalid workspace tool arguments")
    digest = arguments["workspace_digest"]
    if type(digest) is not str or _SHA256.fullmatch(digest) is None:
        raise ValueError("workspace_digest must be a lowercase SHA-256 digest")
    WorkspaceEdit.from_dict(arguments["edit"])


class ScopedWorkspace:
    def __init__(self, spec: WorkspaceSpec) -> None:
        if not isinstance(spec, WorkspaceSpec):
            raise TypeError("a host-owned WorkspaceSpec is required")
        self.spec = spec

    def validate_identity(self) -> None:
        """Check the original root identity without repinning or reading a file."""
        try:
            descriptor = _open_absolute_directory(self.spec.root)
        except OSError:
            raise WorkspaceRejected("unsafe_path") from None
        try:
            info = os.fstat(descriptor)
            if (info.st_dev, info.st_ino) != (self.spec.root_device, self.spec.root_inode):
                raise WorkspaceRejected("workspace_changed")
        finally:
            os.close(descriptor)

    @contextmanager
    def _parent(self, path: str):
        _relative_path(path)
        if path not in self.spec.allowed_paths:
            raise WorkspaceRejected("path_not_allowed")
        try:
            root_fd = _open_absolute_directory(self.spec.root)
        except OSError:
            raise WorkspaceRejected("unsafe_path") from None
        parent_fd = root_fd
        try:
            info = os.fstat(root_fd)
            if (info.st_dev, info.st_ino) != (self.spec.root_device, self.spec.root_inode):
                raise WorkspaceRejected("workspace_changed")
            try:
                fcntl.flock(root_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise WorkspaceRejected("workspace_busy") from None
            try:
                for component in path.split("/")[:-1]:
                    next_fd = os.open(
                        component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                        dir_fd=parent_fd,
                    )
                    if parent_fd != root_fd:
                        os.close(parent_fd)
                    parent_fd = next_fd
            except OSError:
                raise WorkspaceRejected("unsafe_path") from None
            yield parent_fd, path.split("/")[-1]
        finally:
            if parent_fd != root_fd:
                os.close(parent_fd)
            os.close(root_fd)

    @staticmethod
    def _read(parent_fd: int, name: str) -> tuple[bytes, os.stat_result]:
        try:
            descriptor = os.open(
                name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                dir_fd=parent_fd,
            )
        except OSError as exc:
            code = "missing_file" if exc.errno == errno.ENOENT else "unsafe_file"
            raise WorkspaceRejected(code) from None
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise WorkspaceRejected("unsafe_file")
            if info.st_size > MAX_TEXT_BYTES:
                raise WorkspaceRejected("file_too_large")
            chunks = []
            size = 0
            while True:
                chunk = os.read(descriptor, min(4096, MAX_TEXT_BYTES + 1 - size))
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
                if size > MAX_TEXT_BYTES:
                    raise WorkspaceRejected("file_too_large")
            data = b"".join(chunks)
            try:
                _text_bytes(data.decode("utf-8", errors="strict"))
            except UnicodeError:
                raise WorkspaceRejected("invalid_text") from None
            return data, info
        finally:
            os.close(descriptor)

    def preview(self, path: str, replacement: str) -> WorkspacePreview:
        new_data = _text_bytes(replacement)
        with self._parent(path) as (parent_fd, name):
            before, _ = self._read(parent_fd, name)
        old_digest = _sha256(before)
        edit = WorkspaceEdit(path, old_digest, replacement)
        lines = difflib.unified_diff(
            before.decode("utf-8").splitlines(keepends=True), replacement.splitlines(keepends=True),
            fromfile=f"a/{path}", tofile=f"b/{path}", lineterm="\n",
        )
        diff = "".join(
            line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
            for line in lines
        )
        return WorkspacePreview(edit, diff, old_digest, _sha256(new_data), self.spec.digest)

    def apply(
        self, arguments: Mapping[str, Any], *, fence: WorkspaceFenceToken | None = None,
    ) -> dict[str, Any]:
        try:
            validate_workspace_arguments(arguments)
        except (TypeError, ValueError):
            return self._rejected("invalid_arguments")
        if arguments["workspace_digest"] != self.spec.digest:
            return self._rejected("workspace_mismatch")
        edit = WorkspaceEdit.from_dict(arguments["edit"])
        arguments_digest = _sha256(canonical_json({
            "workspace_digest": self.spec.digest, "edit": edit.to_dict(),
        }).encode("utf-8"))

        def require_live_fence() -> None:
            # Local import avoids making the low-level filesystem module depend
            # on the fence store while its WorkspaceSpec class is being defined.
            from aetheros.workspaces.fencing import (
                WorkspaceFenceError, WorkspaceFenceStore, WorkspaceFenceToken,
            )
            if not isinstance(fence, WorkspaceFenceToken):
                raise WorkspaceRejected("worker_fenced")
            try:
                WorkspaceFenceStore.from_token(fence).assert_live(
                    fence, self.spec, arguments_digest=arguments_digest,
                )
            except WorkspaceFenceError:
                raise WorkspaceRejected("worker_fenced") from None

        try:
            with self._parent(edit.path) as (parent_fd, name):
                if fence is not None:
                    require_live_fence()
                before, info = self._read(parent_fd, name)
                if _sha256(before) != edit.expected_sha256:
                    raise WorkspaceRejected("stale_revision")
                if fence is None:
                    self._replace(parent_fd, name, edit, info)
                else:
                    self._replace_checked(parent_fd, name, edit, info, require_live_fence)
        except WorkspaceRejected as exc:
            return self._rejected(exc.code)
        return {
            "status": "applied",
            "path": edit.path,
            "before_digest": edit.expected_sha256,
            "after_digest": _sha256(edit.replacement.encode("utf-8")),
            "workspace_digest": self.spec.digest,
        }

    def _rejected(self, code: str) -> dict[str, str]:
        if code not in WORKSPACE_REJECTION_CODES:
            raise RuntimeError("unrecognized workspace rejection")
        return {"status": "rejected", "code": code, "workspace_digest": self.spec.digest}

    def _replace(self, parent_fd: int, name: str, edit: WorkspaceEdit, original: os.stat_result) -> None:
        self._replace_checked(parent_fd, name, edit, original)

    def _replace_checked(
        self, parent_fd: int, name: str, edit: WorkspaceEdit, original: os.stat_result,
        before_replace: Callable[[], None] | None = None,
    ) -> None:
        temporary = f".aetheros-{uuid4().hex}.tmp"
        descriptor = None
        try:
            descriptor = os.open(
                temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o600, dir_fd=parent_fd,
            )
            remaining = memoryview(edit.replacement.encode("utf-8"))
            while remaining:
                written = os.write(descriptor, remaining)
                if written <= 0:
                    raise OSError("workspace temporary file write made no progress")
                remaining = remaining[written:]
            # Preserve ordinary permission bits, never setuid/setgid/sticky flags.
            os.fchmod(descriptor, stat.S_IMODE(original.st_mode) & 0o777)
            os.fsync(descriptor)
            current, current_info = self._read(parent_fd, name)
            if (
                (current_info.st_dev, current_info.st_ino) != (original.st_dev, original.st_ino)
                or _sha256(current) != edit.expected_sha256
            ):
                raise WorkspaceRejected("stale_revision")
            if before_replace is not None:
                # The workspace root flock is still held. Revocation uses this
                # same lock, so it cannot race between this check and rename.
                before_replace()
            os.replace(temporary, name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
            # An exception here must propagate as UNKNOWN: the target may already
            # contain the approved bytes even if durability cannot be confirmed.
            os.fsync(parent_fd)
        finally:
            if descriptor is not None:
                os.close(descriptor)
            try:
                os.unlink(temporary, dir_fd=parent_fd)
            except OSError:
                # Cleanup cannot undo a replacement or make an uncertain write
                # safe to replay. A leftover private temporary file is inert.
                pass
