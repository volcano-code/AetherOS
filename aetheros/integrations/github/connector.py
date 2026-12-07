"""One reviewed existing-file replacement, published as a new draft PR.

The host owns authentication, approval and durable one-shot dispatch. This
adapter never retries a write, updates a ref/existing PR, or merges. GitHub
reads are observations, not a cross-resource transaction. An uncertain write
requires read-only inspection, never an automatic retry.
"""

from __future__ import annotations

import base64
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import http.client
import json
import re
import ssl
from typing import Any
from urllib.parse import quote, urlencode
from uuid import UUID

from aetheros.effects.gateway import content_digest
from aetheros.ledger.models import canonical_json, freeze_json

_ORIGIN = "https://api.github.com"
_API_VERSION = "2026-03-10"
_MAX_FILE = 1024 * 1024
_MAX_TOTAL = 8 * _MAX_FILE
_MAX_RESPONSE = 2 * _MAX_FILE
_MAX_TREES = 64
_MAX_ENTRIES = 2048
_HEX40 = re.compile(r"[0-9a-f]{40}\Z")
_HEX64 = re.compile(r"[0-9a-f]{64}\Z")
_REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}\Z")
_MODES = {"100644": "blob", "100755": "blob", "040000": "tree",
          "120000": "blob", "160000": "commit"}
_STAGES = {"preflight", "blob", "tree", "commit", "branch", "pull_request", "verify"}


class GitHubError(RuntimeError):
    """A fixed diagnostic code; never contains response bodies or credentials."""


def _sha(value: Any, size: int = 40) -> str:
    if type(value) is not str or not (_HEX40 if size == 40 else _HEX64).fullmatch(value):
        raise ValueError("invalid Git object or content digest")
    return value


def _uuid(value: Any) -> str:
    if type(value) is not str:
        raise ValueError("run_id must be a canonical UUID")
    try:
        if str(UUID(value)) == value:
            return value
    except ValueError:
        pass
    raise ValueError("run_id must be a canonical UUID")


def _repository(value: Any) -> str:
    if type(value) is not str or not _REPOSITORY.fullmatch(value):
        raise ValueError("repository must be a fixed owner/name")
    if value.split("/")[1] in {".", ".."} or value.endswith(".git"):
        raise ValueError("repository must use its canonical GitHub name")
    return value


def _branch(value: Any) -> str:
    # A deliberately narrow subset of git-check-ref-format, with no URL syntax.
    if (
        type(value) is not str or not 1 <= len(value) <= 200
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./-]*", value)
        or ".." in value or "//" in value or value.endswith((".", "/", ".lock"))
        or any(part.startswith(".") or part.endswith(".lock") for part in value.split("/"))
    ):
        raise ValueError("unsupported branch name")
    return value


def _path(value: Any) -> str:
    if (
        type(value) is not str or not 1 <= len(value.encode("utf-8")) <= 512
        or "\\" in value or value.startswith("/") or len(value.split("/")) > 16
        or any(part in {"", ".", "..", ".git"} for part in value.split("/"))
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise ValueError("unsupported repository path")
    return value


def _text(value: Any, maximum: int, *, multiline: bool = True) -> str:
    if (
        type(value) is not str or not 1 <= len(value.encode("utf-8")) <= maximum
        or "\x00" in value or "\r" in value
        or any(ord(char) < 32 and char not in ("\n\t" if multiline else "") for char in value)
        or (not multiline and value != value.strip())
    ):
        raise ValueError("invalid bounded text")
    return value


def _timestamp(value: Any) -> str:
    if type(value) is not str:
        raise ValueError("commit date must be canonical UTC seconds")
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        raise ValueError("commit date must be canonical UTC seconds") from None
    if parsed.strftime("%Y-%m-%dT%H:%M:%SZ") != value or not 2000 <= parsed.year <= 2100:
        raise ValueError("commit date must be canonical UTC seconds")
    return value


def _object_sha(kind: str, payload: bytes) -> str:
    return hashlib.sha1(f"{kind} {len(payload)}\0".encode("ascii") + payload).hexdigest()


def _blob_sha(content: str) -> str:
    return _object_sha("blob", content.encode("utf-8"))


def _tree_sha(entries: tuple["GitHubTreeEntry", ...]) -> str:
    ordered = sorted(
        entries, key=lambda e: (e.name + ("/" if e.mode == "040000" else "")).encode("utf-8"),
    )
    raw = b"".join(
        e.mode.lstrip("0").encode("ascii") + b" " + e.name.encode("utf-8")
        + b"\0" + bytes.fromhex(e.sha) for e in ordered
    )
    return _object_sha("tree", raw)


def _strict_json(raw: bytes) -> Any:
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError
            result[key] = value
        return result

    def invalid(_):
        raise ValueError

    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=invalid)
    except (ValueError, UnicodeError, RecursionError):
        raise GitHubError("invalid_github_json") from None


@dataclass(frozen=True, slots=True)
class GitHubResponse:
    status: int
    data: Any


@dataclass(frozen=True, slots=True)
class GitHubHTTPTransport:
    """Fixed-origin TLS, no redirects/proxies/ambient credentials/retries.

    Token is deliberately excluded from repr, descriptors and exceptions.
    Timeout bounds each socket operation, not a process-wide total deadline.
    """

    token: str | None = field(default=None, repr=False)
    timeout_seconds: float = 10.0

    def __post_init__(self) -> None:
        if self.token is not None and (
            type(self.token) is not str or not 1 <= len(self.token) <= 4096
            or any(ord(char) < 33 or ord(char) > 126 for char in self.token)
        ):
            raise ValueError("invalid explicit GitHub credential")
        if type(self.timeout_seconds) not in {int, float} or not 1 <= self.timeout_seconds <= 30:
            raise ValueError("GitHub timeout must be between 1 and 30 seconds")

    @property
    def descriptor(self) -> Mapping[str, Any]:
        return freeze_json({
            "type": "github-https-v1", "origin": _ORIGIN, "api_version": _API_VERSION,
            "authentication": "bearer" if self.token is not None else "anonymous",
            "timeout_seconds": float(self.timeout_seconds), "response_bytes": _MAX_RESPONSE,
            "redirects": False, "ambient_proxy": False, "automatic_retries": 0,
        })

    def request(self, method: str, path: str, payload: Mapping[str, Any] | None = None) -> GitHubResponse:
        if (
            method not in {"GET", "POST"} or type(path) is not str
            or not path.startswith("/repos/") or path.startswith("//")
            or any(ord(char) < 33 or ord(char) > 126 for char in path)
            or "#" in path or "\\" in path or "://" in path
            or (method == "GET" and payload is not None)
        ):
            raise GitHubError("invalid_github_request")
        if method == "POST" and self.token is None:
            raise GitHubError("github_write_requires_credential")
        body = None if payload is None else canonical_json(payload).encode("utf-8")
        if body is not None and len(body) > 2 * _MAX_FILE:
            raise GitHubError("github_request_too_large")
        headers = {
            "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": _API_VERSION,
            "User-Agent": "AetherOS-reviewed-delivery/1", "Accept-Encoding": "identity",
        }
        if self.token is not None:
            headers["Authorization"] = "Bearer " + self.token
        if body is not None:
            headers["Content-Type"] = "application/json"
        connection = http.client.HTTPSConnection(
            "api.github.com", timeout=float(self.timeout_seconds), context=ssl.create_default_context(),
        )
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            raw = response.read(_MAX_RESPONSE + 1)
            if len(raw) > _MAX_RESPONSE:
                raise GitHubError("github_response_too_large")
            if 300 <= response.status < 400:
                raise GitHubError("github_redirect_rejected")
            if response.status not in {200, 201}:
                # Error bodies can include echoed input or sensitive details.
                return GitHubResponse(response.status, None)
            if response.getheader("Content-Type", "").split(";", 1)[0].strip() != "application/json":
                raise GitHubError("github_content_type_rejected")
            return GitHubResponse(response.status, _strict_json(raw))
        except GitHubError:
            raise
        except Exception:
            raise GitHubError("github_transport_uncertain") from None
        finally:
            connection.close()


@dataclass(frozen=True, slots=True)
class GitHubFile:
    path: str
    mode: str
    blob_sha: str
    content: str = field(repr=False)

    def __post_init__(self) -> None:
        _path(self.path)
        _sha(self.blob_sha)
        if (
            self.mode not in {"100644", "100755"} or type(self.content) is not str
            or len(self.content.encode("utf-8")) > _MAX_FILE or "\0" in self.content
            or _blob_sha(self.content) != self.blob_sha
        ):
            raise ValueError("invalid reviewed GitHub file")

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.content.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class GitHubTreeEntry:
    name: str
    mode: str
    sha: str

    def __post_init__(self) -> None:
        _path(self.name)
        _sha(self.sha)
        if "/" in self.name or self.mode not in _MODES:
            raise ValueError("invalid Git tree entry")


@dataclass(frozen=True, slots=True)
class GitHubTree:
    path: str
    sha: str
    entries: tuple[GitHubTreeEntry, ...]

    def __post_init__(self) -> None:
        if self.path:
            _path(self.path)
        _sha(self.sha)
        object.__setattr__(self, "entries", tuple(self.entries))
        if (
            len(self.entries) > _MAX_ENTRIES or not all(type(e) is GitHubTreeEntry for e in self.entries)
            or len({e.name for e in self.entries}) != len(self.entries)
            or tuple(sorted(self.entries, key=lambda e: e.name)) != self.entries
            or _tree_sha(self.entries) != self.sha
        ):
            raise ValueError("Git tree content does not match its identity")

    def to_dict(self) -> dict[str, Any]:
        return {"path": self.path, "sha": self.sha, "entries": [asdict(e) for e in self.entries]}


@dataclass(frozen=True, slots=True)
class GitHubBase:
    repository_full_name: str
    repository_id: int
    base_branch: str
    commit_sha: str
    tree_sha: str
    connector_digest: str
    files: tuple[GitHubFile, ...]
    trees: tuple[GitHubTree, ...]

    def __post_init__(self) -> None:
        _repository(self.repository_full_name)
        _branch(self.base_branch)
        _sha(self.commit_sha)
        _sha(self.tree_sha)
        _sha(self.connector_digest, 64)
        object.__setattr__(self, "files", tuple(self.files))
        object.__setattr__(self, "trees", tuple(self.trees))
        if (
            type(self.repository_id) is not int or self.repository_id <= 0
            or not 1 <= len(self.files) <= 128 or not 1 <= len(self.trees) <= _MAX_TREES
            or not all(type(f) is GitHubFile for f in self.files)
            or not all(type(t) is GitHubTree for t in self.trees)
            or tuple(sorted(self.files, key=lambda f: f.path)) != self.files
            or tuple(sorted(self.trees, key=lambda t: t.path)) != self.trees
            or len({f.path for f in self.files}) != len(self.files)
            or len({t.path for t in self.trees}) != len(self.trees)
            or sum(len(f.content.encode("utf-8")) for f in self.files) > _MAX_TOTAL
        ):
            raise ValueError("invalid GitHub base")
        trees = {tree.path: tree for tree in self.trees}
        if "" not in trees or trees[""].sha != self.tree_sha:
            raise ValueError("base root tree missing")
        used = {""}
        for item in (*self.files, *self.trees[1:]):
            parent, _, leaf = item.path.rpartition("/")
            node = trees.get(parent)
            entry = next((e for e in node.entries if e.name == leaf), None) if node else None
            wanted_sha = item.blob_sha if type(item) is GitHubFile else item.sha
            wanted_mode = item.mode if type(item) is GitHubFile else "040000"
            if entry is None or entry.sha != wanted_sha or entry.mode != wanted_mode:
                raise ValueError("base paths do not match the exact tree")
        for file in self.files:
            parent = file.path.rpartition("/")[0]
            while parent:
                used.add(parent)
                parent = parent.rpartition("/")[0]
        if set(trees) != used:
            raise ValueError("base contains unrelated or missing tree nodes")

    def to_dict(self) -> dict[str, Any]:
        return {
            "repository_full_name": self.repository_full_name, "repository_id": self.repository_id,
            "base_branch": self.base_branch, "commit_sha": self.commit_sha,
            "tree_sha": self.tree_sha, "connector_digest": self.connector_digest,
            "files": [f.to_dict() for f in self.files], "trees": [t.to_dict() for t in self.trees],
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "GitHubBase":
        try:
            item = dict(value)
            item["files"] = tuple(GitHubFile(**f) for f in item["files"])
            item["trees"] = tuple(
                GitHubTree(t["path"], t["sha"], tuple(GitHubTreeEntry(**e) for e in t["entries"]))
                for t in item["trees"] if set(t) == {"path", "sha", "entries"}
            )
            result = cls(**item)
            if canonical_json(result.to_dict()) != canonical_json(value):
                raise ValueError
            return result
        except (KeyError, TypeError, AttributeError, ValueError):
            raise ValueError("invalid serialized GitHub base") from None

    @property
    def digest(self) -> str:
        return content_digest(self.to_dict())


@dataclass(frozen=True, slots=True)
class GitHubDeliveryPlan:
    run_id: str
    connector_digest: str
    base: GitHubBase
    path: str
    replacement: str = field(repr=False)
    title: str
    body: str = field(repr=False)
    commit_message: str
    author_name: str
    author_email: str
    committed_at: str

    def __post_init__(self) -> None:
        _uuid(self.run_id)
        _sha(self.connector_digest, 64)
        _path(self.path)
        _text(self.title, 256, multiline=False)
        _text(self.body, 32 * 1024)
        _text(self.commit_message, 4096)
        _text(self.author_name, 100, multiline=False)
        _text(self.author_email, 254, multiline=False)
        _timestamp(self.committed_at)
        if (
            type(self.base) is not GitHubBase or self.base.connector_digest != self.connector_digest
            or type(self.replacement) is not str or "\0" in self.replacement
            or len(self.replacement.encode("utf-8")) > _MAX_FILE
            or self.path not in {f.path for f in self.base.files}
            or any(char in self.author_name + self.author_email for char in "<>\n\r")
            or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_{|}~-]+@[A-Za-z0-9.-]+", self.author_email)
            or not self.body.endswith(f"<!-- aetheros-delivery:{self.run_id} -->")
            or not self.commit_message.endswith(f"AetherOS-Delivery: {self.run_id}")
        ):
            raise ValueError("invalid delivery plan")
        if self.blob_sha == self.original.blob_sha:
            raise ValueError("delivery requires an actual file change")

    @property
    def original(self) -> GitHubFile:
        return next(f for f in self.base.files if f.path == self.path)

    @property
    def head_branch(self) -> str:
        return "aetheros/pr-" + self.run_id

    @property
    def blob_sha(self) -> str:
        return _blob_sha(self.replacement)

    @property
    def tree_sha(self) -> str:
        trees = {tree.path: tree for tree in self.base.trees}
        path, child_sha = self.path, self.blob_sha
        while True:
            parent, _, leaf = path.rpartition("/")
            node = trees[parent]
            entries = tuple(
                GitHubTreeEntry(e.name, e.mode, child_sha) if e.name == leaf else e
                for e in node.entries
            )
            child_sha = _tree_sha(entries)
            if not parent:
                return child_sha
            path = parent

    @property
    def commit_sha(self) -> str:
        seconds = int(datetime.strptime(self.committed_at, "%Y-%m-%dT%H:%M:%SZ")
                      .replace(tzinfo=timezone.utc).timestamp())
        identity = f"{self.author_name} <{self.author_email}> {seconds} +0000"
        raw = (
            f"tree {self.tree_sha}\nparent {self.base.commit_sha}\n"
            f"author {identity}\ncommitter {identity}\n\n{self.commit_message}"
        ).encode("utf-8")
        return _object_sha("commit", raw)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id, "connector_digest": self.connector_digest,
            "base": self.base.to_dict(), "path": self.path, "replacement": self.replacement,
            "title": self.title, "body": self.body, "commit_message": self.commit_message,
            "author_name": self.author_name, "author_email": self.author_email,
            "committed_at": self.committed_at,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "GitHubDeliveryPlan":
        try:
            item = dict(value)
            item["base"] = GitHubBase.from_dict(item["base"])
            result = cls(**item)
            if canonical_json(result.to_dict()) != canonical_json(value):
                raise ValueError
            return result
        except (TypeError, KeyError, AttributeError, ValueError):
            raise ValueError("invalid serialized GitHub delivery plan") from None

    @property
    def digest(self) -> str:
        return content_digest(self.to_dict())


@dataclass(frozen=True, slots=True)
class GitHubPublication:
    run_id: str
    status: str
    stage: str
    reason_code: str
    tree_sha: str
    commit_sha: str
    head_branch: str
    pr_number: int | None = None
    pr_url: str | None = None

    def __post_init__(self) -> None:
        _uuid(self.run_id)
        _sha(self.tree_sha)
        _sha(self.commit_sha)
        if (
            self.status not in {"published", "rejected", "unknown"} or self.stage not in _STAGES
            or self.reason_code not in {"verified_draft", "preflight_rejected", "delivery_uncertain"}
            or self.head_branch != "aetheros/pr-" + self.run_id
            or (self.pr_number is None) != (self.pr_url is None)
            or (self.pr_number is not None and (type(self.pr_number) is not int or self.pr_number < 1))
            or (self.pr_url is not None and (
                type(self.pr_url) is not str or not re.fullmatch(
                    r"https://github\.com/[A-Za-z0-9-]+/[A-Za-z0-9_.-]+/pull/[1-9][0-9]*", self.pr_url,
                ) or not self.pr_url.endswith("/" + str(self.pr_number))
            ))
            or (self.status == "published" and (
                self.stage != "verify" or self.reason_code != "verified_draft" or self.pr_number is None
            ))
            or (self.status == "rejected" and (
                self.stage != "preflight" or self.reason_code != "preflight_rejected"
                or self.pr_number is not None
            ))
            or (self.status == "unknown" and self.reason_code != "delivery_uncertain")
        ):
            raise ValueError("invalid GitHub publication receipt")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "GitHubPublication":
        try:
            return cls(**value)
        except (TypeError, ValueError):
            raise ValueError("invalid serialized GitHub publication") from None


@dataclass(frozen=True, slots=True)
class GitHubObservation:
    run_id: str
    status: str
    tree_sha: str
    commit_sha: str
    head_branch: str
    pr_number: int | None = None
    pr_url: str | None = None

    def __post_init__(self) -> None:
        _uuid(self.run_id)
        _sha(self.tree_sha)
        _sha(self.commit_sha)
        if self.status not in {"matched", "absent", "diverged", "unknown"}:
            raise ValueError("invalid GitHub observation")
        # Reuse target/URL validation without making an effect success claim.
        GitHubPublication(
            self.run_id, "unknown", "verify", "delivery_uncertain", self.tree_sha,
            self.commit_sha, self.head_branch, self.pr_number, self.pr_url,
        )
        if self.status == "matched" and self.pr_number is None:
            raise ValueError("matched observation needs an exact PR")
        if self.status == "absent" and self.pr_number is not None:
            raise ValueError("absent observation cannot contain a PR")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "GitHubObservation":
        try:
            return cls(**value)
        except (TypeError, ValueError):
            raise ValueError("invalid serialized GitHub observation") from None


@dataclass(frozen=True, slots=True)
class _ConnectorConfig:
    repository_full_name: str
    repository_id: int
    transport_descriptor: Mapping[str, Any]


class GitHubConnector:
    """One fixed repository and immutable transport policy.

    Injected transports are trusted host adapters with a descriptor and a
    request(method, path, payload=None) method returning GitHubResponse.
    A test peer demonstrates the protocol, not live GitHub delivery.
    """

    def __init__(self, repository_full_name: str, repository_id: int, transport: Any) -> None:
        _repository(repository_full_name)
        if type(repository_id) is not int or repository_id <= 0:
            raise ValueError("repository_id must be a positive integer")
        if not callable(getattr(transport, "request", None)) or not isinstance(transport.descriptor, Mapping):
            raise TypeError("transport must implement the reviewed request contract")
        self._config = _ConnectorConfig(
            repository_full_name, repository_id, freeze_json(transport.descriptor),
        )
        self._transport = transport

    def __setattr__(self, name: str, value: Any) -> None:
        if name in {"_config", "_transport"} and hasattr(self, name):
            raise AttributeError("GitHub connector policy is immutable")
        object.__setattr__(self, name, value)

    @property
    def repository_full_name(self) -> str:
        return self._config.repository_full_name

    @property
    def repository_id(self) -> int:
        return self._config.repository_id

    @property
    def descriptor(self) -> Mapping[str, Any]:
        return freeze_json({
            "version": "aetheros.github-draft.v1", "repository_full_name": self.repository_full_name,
            "repository_id": self.repository_id, "origin": _ORIGIN, "api_version": _API_VERSION,
            "transport": self._config.transport_descriptor, "existing_text_file_changes": 1,
            "head_prefix": "aetheros/pr-", "draft": True, "maintainer_can_modify": False,
            "writes": ("create_blob", "create_tree", "create_commit", "create_ref", "create_draft_pr"),
            "automatic_retries": 0, "max_file_bytes": _MAX_FILE, "max_files": 128,
            "max_total_bytes": _MAX_TOTAL, "max_tree_nodes": _MAX_TREES,
            "max_entries_per_tree": _MAX_ENTRIES,
        })

    @property
    def digest(self) -> str:
        return content_digest(self.descriptor)

    @property
    def _prefix(self) -> str:
        return "/repos/" + self.repository_full_name

    def _request(self, method: str, suffix: str, payload=None, *, absent=False):
        if canonical_json(self._transport.descriptor) != canonical_json(self._config.transport_descriptor):
            raise GitHubError("github_transport_policy_changed")
        response = self._transport.request(method, self._prefix + suffix, payload)
        if type(response) is not GitHubResponse or type(response.status) is not int:
            raise GitHubError("invalid_github_response")
        if absent and response.status == 404:
            return None
        if response.status != (200 if method == "GET" else 201):
            raise GitHubError("github_request_rejected")
        return response.data

    def _repo(self) -> None:
        data = self._request("GET", "")
        if (
            not isinstance(data, Mapping) or type(data.get("id")) is not int
            or data["id"] != self.repository_id or data.get("full_name") != self.repository_full_name
            or data.get("archived") is not False or data.get("disabled") is not False
        ):
            raise GitHubError("github_repository_identity_changed")

    def _ref(self, branch: str, *, absent=False) -> str | None:
        data = self._request("GET", "/git/ref/heads/" + quote(_branch(branch), safe="/"), absent=absent)
        if data is None and absent:
            return None
        if (
            not isinstance(data, Mapping) or data.get("ref") != "refs/heads/" + branch
            or not isinstance(data.get("object"), Mapping)
            or data["object"].get("type") != "commit"
        ):
            raise GitHubError("invalid_github_ref")
        return _sha(data["object"].get("sha"))

    def _commit(self, sha: str) -> Mapping[str, Any]:
        data = self._request("GET", "/git/commits/" + _sha(sha))
        if not isinstance(data, Mapping) or data.get("sha") != sha:
            raise GitHubError("invalid_github_commit")
        _sha(data.get("tree", {}).get("sha"))
        return data

    def read_base(self, base_branch: str, paths) -> GitHubBase:
        _branch(base_branch)
        paths = tuple(sorted(_path(path) for path in paths))
        if not 1 <= len(paths) <= 128 or len(set(paths)) != len(paths):
            raise ValueError("base requires 1..128 distinct exact paths")
        self._repo()
        commit_sha = self._ref(base_branch)
        commit = self._commit(commit_sha)
        root_sha = commit["tree"]["sha"]
        trees = {}

        def tree(path, sha):
            if path in trees:
                return trees[path]
            if len(trees) >= _MAX_TREES:
                raise GitHubError("github_tree_limit")
            data = self._request("GET", "/git/trees/" + sha)
            if (
                not isinstance(data, Mapping) or data.get("sha") != sha
                or data.get("truncated") is not False or not isinstance(data.get("tree"), list)
                or len(data["tree"]) > _MAX_ENTRIES
            ):
                raise GitHubError("github_tree_rejected")
            entries = []
            for item in data["tree"]:
                if (
                    not isinstance(item, Mapping) or item.get("mode") not in _MODES
                    or item.get("type") != _MODES[item["mode"]]
                ):
                    raise GitHubError("github_tree_entry_rejected")
                entries.append(GitHubTreeEntry(item["path"], item["mode"], item["sha"]))
            result = GitHubTree(path, sha, tuple(sorted(entries, key=lambda e: e.name)))
            trees[path] = result
            return result

        files = []
        total = 0
        for path in paths:
            node = tree("", root_sha)
            parent = ""
            parts = path.split("/")
            for index, leaf in enumerate(parts):
                entry = next((e for e in node.entries if e.name == leaf), None)
                if entry is None:
                    raise GitHubError("github_file_missing")
                if index < len(parts) - 1:
                    if entry.mode != "040000":
                        raise GitHubError("github_path_is_not_directory")
                    parent = parent + "/" + leaf if parent else leaf
                    node = tree(parent, entry.sha)
                else:
                    if entry.mode not in {"100644", "100755"}:
                        raise GitHubError("github_file_type_rejected")
                    blob = self._request("GET", "/git/blobs/" + entry.sha)
                    if (
                        not isinstance(blob, Mapping) or blob.get("sha") != entry.sha
                        or blob.get("encoding") != "base64" or type(blob.get("content")) is not str
                        or type(blob.get("size")) is not int or not 0 <= blob["size"] <= _MAX_FILE
                    ):
                        raise GitHubError("github_blob_rejected")
                    try:
                        raw = base64.b64decode(blob["content"].replace("\n", ""), validate=True)
                        content = raw.decode("utf-8")
                    except (ValueError, UnicodeError):
                        raise GitHubError("github_blob_encoding_rejected") from None
                    if len(raw) != blob["size"] or _object_sha("blob", raw) != entry.sha:
                        raise GitHubError("github_blob_identity_changed")
                    total += len(raw)
                    if total > _MAX_TOTAL:
                        raise GitHubError("github_total_file_limit")
                    files.append(GitHubFile(path, entry.mode, entry.sha, content))
        if self._ref(base_branch) != commit_sha:
            raise GitHubError("github_base_changed")
        return GitHubBase(
            self.repository_full_name, self.repository_id, base_branch, commit_sha, root_sha,
            self.digest, tuple(files), tuple(trees[path] for path in sorted(trees)),
        )

    def build_plan(
        self, base: GitHubBase, run_id: str, replacements: Mapping[str, str], *,
        title: str, body: str, commit_message: str, author_name: str, author_email: str,
        committed_at: datetime | str,
    ) -> GitHubDeliveryPlan:
        if (
            type(base) is not GitHubBase or base.connector_digest != self.digest
            or base.repository_full_name != self.repository_full_name
            or base.repository_id != self.repository_id
            or not isinstance(replacements, Mapping) or len(replacements) != 1
        ):
            raise ValueError("delivery requires this connector's exact base and one replacement")
        _uuid(run_id)
        _text(body, 31 * 1024)
        _text(commit_message, 3900)
        if isinstance(committed_at, datetime):
            if committed_at.tzinfo is None or committed_at.utcoffset() is None:
                raise ValueError("commit date must be timezone-aware")
            committed_at = committed_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        path, replacement = next(iter(replacements.items()))
        return GitHubDeliveryPlan(
            run_id, self.digest, base, path, replacement, title,
            body + f"\n\n<!-- aetheros-delivery:{run_id} -->",
            commit_message + f"\n\nAetherOS-Delivery: {run_id}",
            author_name, author_email, committed_at,
        )

    def _validate_plan(self, plan: GitHubDeliveryPlan) -> None:
        if (
            type(plan) is not GitHubDeliveryPlan or plan.connector_digest != self.digest
            or plan.base.repository_full_name != self.repository_full_name
            or plan.base.repository_id != self.repository_id
        ):
            raise GitHubError("github_plan_policy_changed")

    def _base_current(self, plan: GitHubDeliveryPlan) -> None:
        self._repo()
        if self._ref(plan.base.base_branch) != plan.base.commit_sha:
            raise GitHubError("github_base_changed")

    def _verify_commit(self, data, plan: GitHubDeliveryPlan) -> None:
        who = {"name": plan.author_name, "email": plan.author_email, "date": plan.committed_at}
        if (
            not isinstance(data, Mapping) or data.get("sha") != plan.commit_sha
            or data.get("tree", {}).get("sha") != plan.tree_sha
            or [p.get("sha") for p in data.get("parents", [])] != [plan.base.commit_sha]
            or data.get("message") != plan.commit_message
            or any(data.get(role) != who for role in ("author", "committer"))
        ):
            raise GitHubError("github_commit_mismatch")

    def _verify_pr(self, data, plan: GitHubDeliveryPlan) -> tuple[int, str]:
        if not isinstance(data, Mapping):
            raise GitHubError("github_pr_mismatch")
        number = data.get("number")
        if (
            type(number) is not int or number < 1 or data.get("state") != "open"
            or data.get("draft") is not True or data.get("merged", False) is not False
            or data.get("title") != plan.title or data.get("body") != plan.body
            or data.get("maintainer_can_modify") is not False
            or data.get("html_url") != f"https://github.com/{self.repository_full_name}/pull/{number}"
        ):
            raise GitHubError("github_pr_mismatch")
        for role, ref, sha in (
            ("head", plan.head_branch, plan.commit_sha),
            ("base", plan.base.base_branch, plan.base.commit_sha),
        ):
            value = data.get(role, {})
            repo = value.get("repo", {}) if isinstance(value, Mapping) else {}
            if (
                not isinstance(value, Mapping) or value.get("ref") != ref or value.get("sha") != sha
                or not isinstance(repo, Mapping) or type(repo.get("id")) is not int
                or repo["id"] != self.repository_id or repo.get("full_name") != self.repository_full_name
            ):
                raise GitHubError("github_pr_target_mismatch")
        return number, data["html_url"]

    def publish(
        self, plan: GitHubDeliveryPlan, progress: Callable[[Mapping[str, Any]], None] | None = None,
    ) -> GitHubPublication:
        """Attempt once; any uncertain write returns UNKNOWN.

        Progress callback runs before/after each of five writes. A durable
        callback records its before event before permitting the request.
        Callback failure stops further writes. It does not roll back GitHub.
        """
        self._validate_plan(plan)
        stage, attempted = "preflight", False
        pr_number = pr_url = None

        def write(suffix, payload, expected_sha):
            nonlocal attempted
            event = {"stage": stage, "phase": "before", "expected_sha": expected_sha, "pr_number": None}
            if progress is not None:
                progress(freeze_json(event))
            attempted = True
            return self._request("POST", suffix, payload)

        def acknowledged(expected_sha, number=None):
            if progress is not None:
                progress(freeze_json({
                    "stage": stage, "phase": "after", "expected_sha": expected_sha, "pr_number": number,
                }))

        try:
            self._base_current(plan)
            if self._ref(plan.head_branch, absent=True) is not None:
                raise GitHubError("github_head_already_exists")
            stage = "blob"
            data = write("/git/blobs", {
                "content": base64.b64encode(plan.replacement.encode("utf-8")).decode("ascii"),
                "encoding": "base64",
            }, plan.blob_sha)
            if not isinstance(data, Mapping) or data.get("sha") != plan.blob_sha:
                raise GitHubError("github_blob_mismatch")
            acknowledged(plan.blob_sha)
            stage = "tree"
            data = write("/git/trees", {
                "base_tree": plan.base.tree_sha,
                "tree": [{"path": plan.path, "mode": plan.original.mode, "type": "blob", "sha": plan.blob_sha}],
            }, plan.tree_sha)
            if not isinstance(data, Mapping) or data.get("sha") != plan.tree_sha:
                raise GitHubError("github_created_tree_mismatch")
            acknowledged(plan.tree_sha)
            stage = "commit"
            who = {"name": plan.author_name, "email": plan.author_email, "date": plan.committed_at}
            data = write("/git/commits", {
                "message": plan.commit_message, "tree": plan.tree_sha, "parents": [plan.base.commit_sha],
                "author": who, "committer": who,
            }, plan.commit_sha)
            self._verify_commit(data, plan)
            acknowledged(plan.commit_sha)
            self._verify_commit(self._commit(plan.commit_sha), plan)
            self._base_current(plan)
            if self._ref(plan.head_branch, absent=True) is not None:
                raise GitHubError("github_head_already_exists")
            stage = "branch"
            data = write("/git/refs", {
                "ref": "refs/heads/" + plan.head_branch, "sha": plan.commit_sha,
            }, plan.commit_sha)
            if (
                not isinstance(data, Mapping) or data.get("ref") != "refs/heads/" + plan.head_branch
                or data.get("object", {}).get("sha") != plan.commit_sha
                or data.get("object", {}).get("type") != "commit"
            ):
                raise GitHubError("github_created_ref_mismatch")
            acknowledged(plan.commit_sha)
            self._base_current(plan)
            if self._ref(plan.head_branch) != plan.commit_sha:
                raise GitHubError("github_head_changed")
            stage = "pull_request"
            data = write("/pulls", {
                "title": plan.title, "body": plan.body, "head": plan.head_branch,
                "base": plan.base.base_branch, "draft": True, "maintainer_can_modify": False,
            }, None)
            pr_number, pr_url = self._verify_pr(data, plan)
            acknowledged(None, pr_number)
            stage = "verify"
            current = self._request("GET", "/pulls/" + str(pr_number))
            if self._verify_pr(current, plan) != (pr_number, pr_url):
                raise GitHubError("github_pr_changed")
            self._base_current(plan)
            if self._ref(plan.head_branch) != plan.commit_sha:
                raise GitHubError("github_head_changed")
            return GitHubPublication(
                plan.run_id, "published", stage, "verified_draft", plan.tree_sha, plan.commit_sha,
                plan.head_branch, pr_number, pr_url,
            )
        except Exception:
            return GitHubPublication(
                plan.run_id, "unknown" if attempted else "rejected",
                stage if attempted else "preflight",
                "delivery_uncertain" if attempted else "preflight_rejected",
                plan.tree_sha, plan.commit_sha, plan.head_branch, pr_number, pr_url,
            )

    def observe(self, plan: GitHubDeliveryPlan) -> GitHubObservation:
        """Read-only observation; ABSENT never authorizes another attempt."""
        self._validate_plan(plan)
        status, number, url = "unknown", None, None
        try:
            self._repo()
            base_sha = self._ref(plan.base.base_branch)
            head_sha = self._ref(plan.head_branch, absent=True)
            if base_sha != plan.base.commit_sha or head_sha not in {None, plan.commit_sha}:
                status = "diverged"
            else:
                query = urlencode({
                    "state": "all", "head": self.repository_full_name.split("/")[0] + ":" + plan.head_branch,
                    "base": plan.base.base_branch, "per_page": 2, "page": 1,
                })
                prs = self._request("GET", "/pulls?" + query)
                if not isinstance(prs, list):
                    raise GitHubError("invalid_github_pr_list")
                if head_sha is None and not prs:
                    status = "absent"
                elif head_sha is None or len(prs) != 1:
                    status = "diverged"
                else:
                    self._verify_commit(self._commit(plan.commit_sha), plan)
                    # GitHub list responses omit detail-only fields such as
                    # maintainer_can_modify. Use the candidate only to select
                    # a fixed-repository detail GET; verify every approved
                    # property against that complete response below.
                    candidate = prs[0]
                    candidate_number = candidate.get("number") if isinstance(candidate, Mapping) else None
                    if type(candidate_number) is not int or candidate_number < 1:
                        raise GitHubError("invalid_github_pr_candidate")
                    candidate_url = f"https://github.com/{self.repository_full_name}/pull/{candidate_number}"
                    if candidate.get("html_url") != candidate_url:
                        raise GitHubError("invalid_github_pr_candidate")
                    detail = self._request("GET", "/pulls/" + str(candidate_number))
                    verified = self._verify_pr(detail, plan)
                    if verified != (candidate_number, candidate_url):
                        raise GitHubError("github_pr_changed")
                    number, url = verified
                    self._base_current(plan)
                    if self._ref(plan.head_branch) != plan.commit_sha:
                        raise GitHubError("github_head_changed")
                    status = "matched"
        except Exception:
            status = "unknown"
        return GitHubObservation(
            plan.run_id, status, plan.tree_sha, plan.commit_sha, plan.head_branch, number, url,
        )

    reconcile = observe
