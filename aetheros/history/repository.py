"""Read immutable local Git objects. Model view and judge inputs are separate by construction."""

from dataclasses import dataclass
from pathlib import Path
import re
import subprocess

from .snapshot import digest

_OBJECT = re.compile(r"[0-9a-f]{40}")
_SOURCE = re.compile(r"src/[a-z_]\w*/[a-z_]\w*\.py", re.ASCII)
_FILE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_][A-Za-z0-9_.-]*)*", re.ASCII)


@dataclass(frozen=True)
class Revision:
    commit: str
    tree: str

    def __post_init__(self):
        if not all(_OBJECT.fullmatch(value) for value in (self.commit, self.tree)):
            raise ValueError("expected pinned Git objects")


@dataclass(frozen=True)
class Repository:
    """Trusted profile. Paths are relative to the Git root, never taken from a prompt."""

    name: str
    package: str
    license_path: str
    license_sha256: str
    readable: tuple[str, ...]

    def __post_init__(self):
        if (not re.fullmatch(r"[\w-]+/[\w-]+", self.name, re.ASCII)
                or not re.fullmatch(r"[a-z_]\w*", self.package, re.ASCII)
                or not re.fullmatch(r"LICEN[SC]E(?:\.txt)?", self.license_path)
                or not re.fullmatch(r"[0-9a-f]{64}", self.license_sha256)
                or not 3 <= len(set(self.readable)) == len(self.readable) <= 32):
            raise ValueError("invalid repository profile")
        for path in self.readable:
            if (not _SOURCE.fullmatch(path) or not path.startswith(self.prefix)
                    or re.search(r"/(tests?|testing|conftest|__init__)(?:[_.]|/)", path)
                    or re.search(r"credential|holdout|secret|oracle|private", path)):
                raise ValueError("invalid localization scope")

    @property
    def prefix(self):
        return f"src/{self.package}/"

    def directory(self, root):
        return Path(root) / (self.name.split("/")[1] + ".git")


class GitSource:
    """Only cat-file, ls-tree and diff-free pinned sources. No hooks, remotes or lazy fetch."""

    def __init__(self, directory: Path, revision: Revision, profile: Repository):
        self.path = directory.resolve(strict=True)
        self.revision = revision
        self.profile = profile
        raw = self._git("cat-file", "commit", revision.commit)
        headers = raw.split(b"\n\n", 1)[0].splitlines()
        if headers[0] != b"tree " + revision.tree.encode():
            raise ValueError("wrong Git tree")
        self.parents = tuple(line.split()[1].decode() for line in headers if line.startswith(b"parent "))
        self.blobs = {}
        for row in self._git("ls-tree", "-r", "-l", "-z", revision.tree).split(b"\0"):
            if not row:
                continue
            meta, path = row.split(b"\t", 1)
            mode, kind, blob, size = meta.split()
            name = path.decode("utf-8")
            if (name.startswith(profile.prefix) and name.endswith(".py")
                    and (mode != b"100644" or kind != b"blob" or not _SOURCE.fullmatch(name))):
                raise ValueError("nested or nonregular Python source outside profile")
            if mode == b"100644" and kind == b"blob":
                self.blobs[name] = (blob.decode(), int(size))
        if digest(self.read([profile.license_path])[profile.license_path]) != profile.license_sha256:
            raise ValueError("wrong license")

    def _git(self, *args, data=b""):
        return subprocess.run(
            ["git", "--no-replace-objects", *args], cwd=self.path, input=data, capture_output=True,
            timeout=20, check=True, env={
                "PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0",
                "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "",
                "GIT_CEILING_DIRECTORIES": str(self.path.parent),
            },
        ).stdout

    def read(self, paths):
        wanted = tuple(paths)
        if (not 1 <= len(wanted) <= 100 or len(set(wanted)) != len(wanted)
                or any(not _FILE.fullmatch(p) or p not in self.blobs for p in wanted)):
            raise ValueError("missing or unsupported Git path")
        objects = [self.blobs[path] for path in wanted]
        if max(s for _, s in objects) > 512 * 1024 or sum(s for _, s in objects) > 5 * 1024**2:
            raise ValueError("source limit")
        data = self._git("cat-file", "--batch", data=b"".join(b.encode()+b"\n" for b, _ in objects))
        files = {}
        pos = 0
        for path, (blob, size) in zip(wanted, objects, strict=True):
            header = f"{blob} blob {size}\n".encode()
            if not data.startswith(header, pos):
                raise ValueError("unconfirmed blob")
            pos += len(header)
            files[path] = data[pos:pos+size]
            pos += size
            if not data.startswith(b"\n", pos):
                raise ValueError("truncated blob")
            pos += 1
        if pos != len(data):
            raise ValueError("unexpected blob data")
        return files

    def sources(self):
        return self.read(sorted(p for p in self.blobs if p.startswith(self.profile.prefix)
                                and _SOURCE.fullmatch(p)))


@dataclass(frozen=True)
class Defect:
    key: str
    repository: Repository
    number: int
    parent: Revision
    fixed: Revision
    edits: tuple[str, ...]

    def __post_init__(self):
        if (not re.fullmatch(r"[A-Z][1-9]\d*", self.key)
                or type(self.number) is not int or self.number < 1
                or self.fixed.commit == self.parent.commit
                or not 1 <= len(set(self.edits)) == len(self.edits)
                or not set(self.edits) <= set(self.repository.readable)):
            raise ValueError("invalid defect policy")

    def at(self, root, revision):
        return GitSource(self.repository.directory(root), revision, self.repository)

    def model_files(self, root):
        # Needs neither the fixed tree nor the upstream tests.
        return self.at(root, self.parent).read(self.repository.readable)

    def authorize(self, root, issue, report):
        """Verify the chosen file and evidence again. This does not authorize writes."""
        from .locator import is_allowed

        if len(self.edits) != 1:
            raise ValueError("requires separate multi-file workflow")
        return is_allowed(report, self.model_files(root), self.parent.commit, issue, self.edits[0])

    def compare(self, root):
        before = self.at(root, self.parent)
        after = self.at(root, self.fixed)
        if not after.parents or after.parents[0] != self.parent.commit:
            raise ValueError("wrong first parent")
        base, fixed = before.sources(), after.sources()
        if (set(base) != set(fixed) or not set(self.repository.readable) <= base.keys()
                or {p for p in base if base[p] != fixed[p]} != set(self.edits)):
            raise ValueError("unregistered source changes")
        return base, fixed, after

    def overlay(self, base, replacements):
        """Test fixtures only. Never write to the caller's source or candidate checkout."""
        if (not replacements or not replacements.keys() <= set(self.edits)
                or not replacements.keys() <= base.keys()
                or any(type(b) is not bytes or not 0 < len(b) <= 512*1024
                       for b in replacements.values())):
            raise ValueError("outside edit scope")
        return {**base, **replacements}
