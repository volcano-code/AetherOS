"""Private, immutable inputs for isolated test execution.

Only explicitly listed editable files and read-only inputs are copied. The
source lock is shared with the governed writer. Snapshots are independent of
later source changes. This is cooperative host-side integrity checking, not protection from
a hostile process with the service account's filesystem permissions.

The container receives only ``snapshot.root``: a read-only tree containing no
manifest, ledger, approval, credential, or parent-directory mount.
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
from aetheros.workspaces.files import WorkspaceSpec, _open_absolute_directory, _relative_path


MAX_SNAPSHOT_FILES = 128
MAX_SNAPSHOT_FILE_BYTES = 1024 * 1024
MAX_SNAPSHOT_BYTES = 8 * 1024 * 1024
MAX_MANIFEST_BYTES = 128 * 1024
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_DIRECTORY_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0) | os.O_CLOEXEC


class SnapshotError(RuntimeError):
    """Unsafe, stale, missing, corrupt, oversized, or conflicting snapshot."""


class SnapshotBusy(SnapshotError):
    """A cooperating workspace writer or snapshot publisher holds the lock."""


def _uuid(value: str) -> str:
    if type(value) is not str:
        raise ValueError("run_id must be a canonical UUID")
    try:
        parsed = UUID(value)
    except ValueError:
        raise ValueError("run_id must be a canonical UUID") from None
    if str(parsed) != value:
        raise ValueError("run_id must be a canonical UUID")
    return value


def _require_digest(value: str) -> None:
    if type(value) is not str or _DIGEST.fullmatch(value) is None:
        raise ValueError("a lowercase SHA-256 digest is required")


def _digest(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class SnapshotFile:
    path: str
    size: int
    sha256: str

    def __post_init__(self) -> None:
        _relative_path(self.path)
        if type(self.size) is not int or not 0 <= self.size <= MAX_SNAPSHOT_FILE_BYTES:
            raise ValueError("invalid snapshot file size")
        _require_digest(self.sha256)

    def to_dict(self) -> dict[str, Any]:
        return {"path": self.path, "size": self.size, "sha256": self.sha256}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> SnapshotFile:
        if not isinstance(value, Mapping) or set(value) != {"path", "size", "sha256"}:
            raise ValueError("invalid snapshot file descriptor")
        return cls(value["path"], value["size"], value["sha256"])


def _revision(files: tuple[SnapshotFile, ...]) -> str:
    return _digest({"version": 1, "files": [item.to_dict() for item in files]})


@dataclass(frozen=True, slots=True)
class WorkspaceSnapshot:
    run_id: str
    workspace_digest: str
    revision: str
    files: tuple[SnapshotFile, ...]
    root: Path
    root_device: int
    root_inode: int

    def __post_init__(self) -> None:
        _uuid(self.run_id)
        _require_digest(self.workspace_digest)
        _require_digest(self.revision)
        if type(self.files) not in (tuple, list) or not 1 <= len(self.files) <= MAX_SNAPSHOT_FILES:
            raise ValueError("invalid snapshot file count")
        files = tuple(self.files)
        if any(not isinstance(item, SnapshotFile) for item in files):
            raise ValueError("snapshot files must be typed descriptors")
        paths = [item.path for item in files]
        if paths != sorted(set(paths)):
            raise ValueError("snapshot files must be unique and sorted")
        if any(parent in paths for path in paths for parent in _parents(path)):
            raise ValueError("snapshot file conflicts with a directory path")
        if sum(item.size for item in files) > MAX_SNAPSHOT_BYTES:
            raise ValueError("snapshot exceeds total byte limit")
        if self.revision != _revision(files):
            raise ValueError("snapshot revision does not match its file manifest")
        if not isinstance(self.root, (str, Path)):
            raise ValueError("snapshot root must be an absolute path")
        root = Path(self.root)
        if not root.is_absolute() or ".." in root.parts:
            raise ValueError("snapshot root must be an absolute path without traversal")
        if type(self.root_device) is not int or self.root_device < 0:
            raise ValueError("invalid snapshot directory device")
        if type(self.root_inode) is not int or self.root_inode < 1:
            raise ValueError("invalid snapshot directory inode")
        object.__setattr__(self, "files", files)
        object.__setattr__(self, "root", root)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": 1,
            "run_id": self.run_id,
            "workspace_digest": self.workspace_digest,
            "revision": self.revision,
            "files": [item.to_dict() for item in self.files],
            "root": str(self.root),
            "root_device": self.root_device,
            "root_inode": self.root_inode,
        }

    @property
    def digest(self) -> str:
        return _digest(self.to_dict())

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> WorkspaceSnapshot:
        fields = {
            "version", "run_id", "workspace_digest", "revision", "files", "root",
            "root_device", "root_inode",
        }
        if not isinstance(value, Mapping) or set(value) != fields:
            raise ValueError("invalid snapshot descriptor")
        if type(value["version"]) is not int or value["version"] != 1:
            raise ValueError("unsupported snapshot version")
        if type(value["root"]) is not str or type(value["files"]) not in (list, tuple):
            raise ValueError("invalid snapshot descriptor types")
        return cls(
            value["run_id"], value["workspace_digest"], value["revision"],
            tuple(SnapshotFile.from_dict(item) for item in value["files"]),
            Path(value["root"]), value["root_device"], value["root_inode"],
        )


def _parents(path: str) -> Iterator[str]:
    components = path.split("/")
    for length in range(1, len(components)):
        yield "/".join(components[:length])


def _fingerprint(info: os.stat_result) -> tuple[int, ...]:
    return (
        info.st_dev, info.st_ino, info.st_mode, info.st_nlink, info.st_uid, info.st_gid,
        info.st_size, info.st_mtime_ns, info.st_ctime_ns,
    )


def _directory(path: Path, *, create: bool = False) -> int:
    descriptor = os.open("/", _DIRECTORY_FLAGS)
    try:
        for component in path.parts[1:]:
            if create:
                try:
                    os.mkdir(component, mode=0o700, dir_fd=descriptor)
                except FileExistsError:
                    pass
                else:
                    os.fsync(descriptor)
            child = os.open(component, _DIRECTORY_FLAGS, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def _check_directory(descriptor: int, mode: int) -> os.stat_result:
    info = os.fstat(descriptor)
    if (
        not stat.S_ISDIR(info.st_mode)
        or stat.S_IMODE(info.st_mode) != mode
        or info.st_uid != os.geteuid()
    ):
        raise SnapshotError("snapshot directory ownership or permissions are unsafe")
    return info


def _read_file(
    parent: int, name: str, *, limit: int, mode: int | None = None,
) -> tuple[bytes, os.stat_result]:
    descriptor = os.open(
        name, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent,
    )
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise SnapshotError("snapshot inputs must be regular single-link files")
        if mode is not None and (
            stat.S_IMODE(info.st_mode) != mode or info.st_uid != os.geteuid()
        ):
            raise SnapshotError("snapshot file ownership or permissions are unsafe")
        if info.st_size > limit:
            raise SnapshotError("snapshot file exceeds byte limit")
        chunks = []
        remaining = limit + 1
        while remaining:
            chunk = os.read(descriptor, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        data = b"".join(chunks)
        if len(data) > limit:
            raise SnapshotError("snapshot file exceeds byte limit")
        after = os.fstat(descriptor)
        current = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if (
            len(data) != info.st_size
            or _fingerprint(info) != _fingerprint(after)
            or _fingerprint(info) != _fingerprint(current)
        ):
            raise SnapshotError("snapshot input changed while being read")
        return data, info
    finally:
        os.close(descriptor)


def _read_source(root: int, path: str) -> tuple[bytes, os.stat_result]:
    parent = os.dup(root)
    try:
        parts = path.split("/")
        for component in parts[:-1]:
            child = os.open(component, _DIRECTORY_FLAGS, dir_fd=parent)
            os.close(parent)
            parent = child
        return _read_file(parent, parts[-1], limit=MAX_SNAPSHOT_FILE_BYTES)
    finally:
        os.close(parent)


def _write_file(parent: int, name: str, raw: bytes, *, mode: int) -> None:
    descriptor = os.open(
        name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
        0o600, dir_fd=parent,
    )
    try:
        remaining = memoryview(raw)
        while remaining:
            written = os.write(descriptor, remaining)
            if written <= 0:
                raise OSError("snapshot write made no progress")
            remaining = remaining[written:]
        os.fchmod(descriptor, mode)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _names(directory: int, limit: int) -> set[str]:
    result = set()
    with os.scandir(directory) as entries:
        for entry in entries:
            result.add(entry.name)
            if len(result) > limit:
                raise SnapshotError("snapshot contains unexpected entries")
    return result


def _remove_staging(parent: int, name: str) -> None:
    """Remove only our unpublished staging directory without following links."""
    try:
        descriptor = os.open(name, _DIRECTORY_FLAGS, dir_fd=parent)
    except FileNotFoundError:
        return
    try:
        os.fchmod(descriptor, 0o700)
        for entry in os.listdir(descriptor):
            info = os.stat(entry, dir_fd=descriptor, follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode):
                _remove_staging(descriptor, entry)
            else:
                os.unlink(entry, dir_fd=descriptor)
    finally:
        os.close(descriptor)
    os.rmdir(name, dir_fd=parent)


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _invalid_constant(value: str) -> None:
    raise ValueError("non-finite JSON value")


class SnapshotStore:
    """Publish one immutable test input tree per run in a private host store."""

    def __init__(self, root: Path | str) -> None:
        if os.name != "posix" or fcntl is None or not hasattr(os, "O_NOFOLLOW"):
            raise NotImplementedError("test snapshots require POSIX no-follow directory APIs")
        path = Path(root).expanduser().absolute()
        if ".." in path.parts:
            raise ValueError("snapshot store root cannot contain traversal")
        try:
            descriptor = _directory(path, create=True)
            try:
                info = _check_directory(descriptor, 0o700)
            finally:
                os.close(descriptor)
        except OSError:
            raise SnapshotError("snapshot store must be a private real directory") from None
        self.root = path
        self._root_identity = (info.st_dev, info.st_ino)

    def _check_root(self, descriptor: int) -> None:
        info = _check_directory(descriptor, 0o700)
        if (info.st_dev, info.st_ino) != self._root_identity:
            raise SnapshotError("snapshot store root identity changed")

    def _check_root_path(self) -> None:
        descriptor = _directory(self.root)
        try:
            self._check_root(descriptor)
        finally:
            os.close(descriptor)

    @contextmanager
    def _store(self, *, write: bool = False) -> Iterator[int]:
        descriptor = None
        try:
            descriptor = _directory(self.root)
            self._check_root(descriptor)
            try:
                lock = fcntl.LOCK_EX if write else fcntl.LOCK_SH
                fcntl.flock(descriptor, lock | fcntl.LOCK_NB)
            except BlockingIOError:
                raise SnapshotBusy("snapshot store is busy") from None
            self._check_root_path()
            yield descriptor
            self._check_root_path()
        except OSError:
            raise SnapshotError("snapshot filesystem operation failed") from None
        finally:
            if descriptor is not None:
                os.close(descriptor)

    @contextmanager
    def _source(self, workspace: WorkspaceSpec) -> Iterator[int]:
        if not isinstance(workspace, WorkspaceSpec):
            raise TypeError("a host-owned WorkspaceSpec is required")
        if (
            self.root.is_relative_to(workspace.root)
            or workspace.root.is_relative_to(self.root)
            or (workspace.root_device, workspace.root_inode) == self._root_identity
        ):
            raise SnapshotError("snapshot store and source workspace must not overlap")
        descriptor = None
        try:
            descriptor = _open_absolute_directory(workspace.root)
            self._check_source_identity(workspace, descriptor)
            try:
                fcntl.flock(descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                raise SnapshotBusy("source workspace is busy") from None
            self._check_source_identity(workspace, descriptor)
            yield descriptor
            self._check_source_identity(workspace, descriptor)
        except OSError:
            raise SnapshotError("source workspace is unavailable or unsafe") from None
        finally:
            if descriptor is not None:
                os.close(descriptor)

    @staticmethod
    def _check_source_identity(workspace: WorkspaceSpec, descriptor: int) -> None:
        expected = workspace.root_device, workspace.root_inode
        info = os.fstat(descriptor)
        if (info.st_dev, info.st_ino) != expected:
            raise SnapshotError("source workspace identity changed")
        current_fd = _open_absolute_directory(workspace.root)
        try:
            current = os.fstat(current_fd)
            if (current.st_dev, current.st_ino) != expected:
                raise SnapshotError("source workspace identity changed")
        finally:
            os.close(current_fd)

    @staticmethod
    def _collect(
        workspace: WorkspaceSpec, descriptor: int,
    ) -> tuple[tuple[SnapshotFile, ...], dict[str, bytes]]:
        paths = workspace.snapshot_paths
        if not 1 <= len(paths) <= MAX_SNAPSHOT_FILES:
            raise SnapshotError("snapshot file count exceeds limit")
        content: dict[str, bytes] = {}
        fingerprints = {}
        files = []
        total = 0
        for path in paths:
            _relative_path(path)
            raw, info = _read_source(descriptor, path)
            total += len(raw)
            if total > MAX_SNAPSHOT_BYTES:
                raise SnapshotError("snapshot exceeds total byte limit")
            content[path] = raw
            fingerprints[path] = _fingerprint(info)
            files.append(SnapshotFile(path, len(raw), hashlib.sha256(raw).hexdigest()))
        # Cooperating writes are already excluded by the shared root lock. This
        # second bounded pass also rejects observable non-cooperating changes.
        for path, raw in content.items():
            current, info = _read_source(descriptor, path)
            if current != raw or _fingerprint(info) != fingerprints[path]:
                raise SnapshotError("source workspace changed during capture")
        return tuple(files), content

    def revision_for(self, workspace: WorkspaceSpec) -> str:
        with self._source(workspace) as descriptor:
            files, _ = self._collect(workspace, descriptor)
            return _revision(files)

    @staticmethod
    def _write_tree(parent: int, content: dict[str, bytes]) -> os.stat_result:
        tree: dict[str, Any] = {}
        for path, raw in content.items():
            current = tree
            parts = path.split("/")
            for component in parts[:-1]:
                current = current.setdefault(component, {})
            current[parts[-1]] = raw

        def write(directory: int, entries: dict[str, Any]) -> None:
            # Keep at most one fd per path component, rather than one per
            # directory in the entire bounded tree.
            for name, value in entries.items():
                if isinstance(value, bytes):
                    _write_file(directory, name, value, mode=0o444)
                else:
                    os.mkdir(name, mode=0o700, dir_fd=directory)
                    child = os.open(name, _DIRECTORY_FLAGS, dir_fd=directory)
                    try:
                        write(child, value)
                    finally:
                        os.close(child)
            os.fchmod(directory, 0o555)
            os.fsync(directory)

        os.mkdir("tree", mode=0o700, dir_fd=parent)
        root = os.open("tree", _DIRECTORY_FLAGS, dir_fd=parent)
        try:
            write(root, tree)
            return os.fstat(root)
        finally:
            os.close(root)

    def capture(
        self, workspace: WorkspaceSpec, *, run_id: str, expected_revision: str | None = None,
    ) -> WorkspaceSnapshot:
        _uuid(run_id)
        if expected_revision is not None:
            _require_digest(expected_revision)
        with self._source(workspace) as source:
            files, content = self._collect(workspace, source)
            revision = _revision(files)
            if expected_revision is not None and revision != expected_revision:
                raise SnapshotError("source workspace revision changed")
            with self._store(write=True) as directory:
                try:
                    os.stat(run_id, dir_fd=directory, follow_symlinks=False)
                except FileNotFoundError:
                    pass
                else:
                    raise SnapshotError("run_id already has a snapshot")
                temporary = ".capture-" + uuid4().hex
                os.mkdir(temporary, mode=0o700, dir_fd=directory)
                staging = os.open(temporary, _DIRECTORY_FLAGS, dir_fd=directory)
                try:
                    info = self._write_tree(staging, content)
                    snapshot = WorkspaceSnapshot(
                        run_id, workspace.digest, revision, files,
                        self.root / run_id / "tree", info.st_dev, info.st_ino,
                    )
                    envelope = {"snapshot": snapshot.to_dict(), "snapshot_digest": snapshot.digest}
                    raw = (canonical_json(envelope) + "\n").encode("utf-8")
                    if len(raw) > MAX_MANIFEST_BYTES:
                        raise SnapshotError("snapshot manifest exceeds byte limit")
                    _write_file(staging, "manifest.json", raw, mode=0o600)
                    os.fsync(staging)
                    self._check_source_identity(workspace, source)
                    self._check_root_path()
                    os.rename(temporary, run_id, src_dir_fd=directory, dst_dir_fd=directory)
                    os.fsync(directory)
                finally:
                    os.close(staging)
                    try:
                        _remove_staging(directory, temporary)
                    except OSError:
                        # An unpublished staging tree is inert. Cleanup must not
                        # hide an uncertain fsync/publication failure.
                        pass
            return snapshot

    @staticmethod
    def _decode(raw: bytes, run_id: str) -> WorkspaceSnapshot:
        try:
            value = json.loads(
                raw.decode("utf-8"), object_pairs_hook=_unique_object,
                parse_constant=_invalid_constant,
            )
            if type(value) is not dict or set(value) != {"snapshot", "snapshot_digest"}:
                raise ValueError("invalid snapshot envelope")
            if raw != (canonical_json(value) + "\n").encode("utf-8"):
                raise ValueError("snapshot manifest is not canonical")
            snapshot = WorkspaceSnapshot.from_dict(value["snapshot"])
            if snapshot.run_id != run_id or snapshot.digest != value["snapshot_digest"]:
                raise ValueError("snapshot identity or digest mismatch")
            return snapshot
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError, UnicodeError):
            raise SnapshotError("snapshot manifest integrity/schema validation failed") from None

    @staticmethod
    def _verify_tree(root: int, snapshot: WorkspaceSnapshot) -> None:
        trie: dict[str, Any] = {}
        for item in snapshot.files:
            current = trie
            parts = item.path.split("/")
            for component in parts[:-1]:
                current = current.setdefault(component, {})
            current[parts[-1]] = item

        def visit(directory: int, expected: dict[str, Any]) -> None:
            _check_directory(directory, 0o555)
            if _names(directory, len(expected)) != set(expected):
                raise SnapshotError("snapshot tree differs from its manifest")
            for name, entry in expected.items():
                if isinstance(entry, SnapshotFile):
                    raw, _ = _read_file(directory, name, limit=MAX_SNAPSHOT_FILE_BYTES, mode=0o444)
                    if len(raw) != entry.size or hashlib.sha256(raw).hexdigest() != entry.sha256:
                        raise SnapshotError("snapshot file digest mismatch")
                else:
                    child = os.open(name, _DIRECTORY_FLAGS, dir_fd=directory)
                    try:
                        visit(child, entry)
                    finally:
                        os.close(child)

        visit(root, trie)

    def load(self, run_id: str) -> WorkspaceSnapshot:
        _uuid(run_id)
        with self._store() as directory:
            run = os.open(run_id, _DIRECTORY_FLAGS, dir_fd=directory)
            try:
                _check_directory(run, 0o700)
                if _names(run, 2) != {"manifest.json", "tree"}:
                    raise SnapshotError("snapshot run directory has unexpected entries")
                raw, _ = _read_file(run, "manifest.json", limit=MAX_MANIFEST_BYTES, mode=0o600)
                snapshot = self._decode(raw, run_id)
                if snapshot.root != self.root / run_id / "tree":
                    raise SnapshotError("snapshot mount path differs from its store")
                root = os.open("tree", _DIRECTORY_FLAGS, dir_fd=run)
                try:
                    info = _check_directory(root, 0o555)
                    if (info.st_dev, info.st_ino) != (snapshot.root_device, snapshot.root_inode):
                        raise SnapshotError("snapshot tree identity changed")
                    self._verify_tree(root, snapshot)
                finally:
                    os.close(root)
                return snapshot
            finally:
                os.close(run)

    def validate(self, snapshot: WorkspaceSnapshot) -> WorkspaceSnapshot:
        if not isinstance(snapshot, WorkspaceSnapshot):
            raise TypeError("a WorkspaceSnapshot is required")
        stored = self.load(snapshot.run_id)
        if stored != snapshot:
            raise SnapshotError("snapshot does not match the published descriptor")
        return stored
