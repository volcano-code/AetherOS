"""Read-only, exact-repository Issue snapshots for trusted-host task intake.

Issue text is untrusted source material. It supplies neither an authenticated
owner nor approval, capabilities, commands, or tool policy. Comments, labels,
attachments, and linked URLs are not fetched by this client.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import re
from typing import Any

from aetheros.effects.gateway import content_digest
from aetheros.ledger.models import canonical_json, freeze_json

from .connector import GitHubError, GitHubResponse, _repository

MAX_ISSUE_BODY_BYTES = 256 * 1024
MAX_ISSUE_TITLE_BYTES = 1024
_LOGIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}(?:\[bot\])?\Z")


class GitHubIssueError(GitHubError):
    """A fixed diagnostic without remote text, credentials, or response bodies."""


def _positive(value: Any) -> None:
    if type(value) is not int or not 1 <= value <= 2**63 - 1:
        raise ValueError("invalid positive GitHub identifier")


def _date(value: Any) -> datetime:
    if type(value) is not str:
        raise ValueError("invalid GitHub Issue timestamp")
    try:
        result = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if result.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
            raise ValueError
    except ValueError:
        raise ValueError("invalid GitHub Issue timestamp") from None
    return result


def _issue_text(value: Any, *, title: bool) -> None:
    limit = MAX_ISSUE_TITLE_BYTES if title else MAX_ISSUE_BODY_BYTES
    if type(value) is not str:
        raise ValueError("invalid GitHub Issue text")
    try:
        if len(value.encode("utf-8")) > limit:
            raise ValueError
    except (ValueError, UnicodeError):
        raise ValueError("invalid GitHub Issue text") from None
    if (
        (title and (not value.strip() or len(value) > 256))
        or any(ord(char) < 32 and char not in ("" if title else "\t\r\n") for char in value)
        or "\x7f" in value
    ):
        raise ValueError("invalid GitHub Issue text")


@dataclass(frozen=True, slots=True)
class GitHubIssueSnapshot:
    repository_full_name: str
    repository_id: int
    issue_id: int
    number: int
    url: str
    title: str = field(repr=False)
    body: str = field(repr=False)
    state: str
    author_id: int
    author_login: str
    created_at: str
    updated_at: str
    locked: bool

    def __post_init__(self) -> None:
        _repository(self.repository_full_name)
        for value in (self.repository_id, self.issue_id, self.number, self.author_id):
            _positive(value)
        _issue_text(self.title, title=True)
        _issue_text(self.body, title=False)
        if (
            self.url != f"https://github.com/{self.repository_full_name}/issues/{self.number}"
            or self.state not in {"open", "closed"} or type(self.locked) is not bool
            or type(self.author_login) is not str or _LOGIN.fullmatch(self.author_login) is None
            or _date(self.created_at) > _date(self.updated_at)
        ):
            raise ValueError("invalid GitHub Issue snapshot")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "GitHubIssueSnapshot":
        try:
            result = cls(**value)
            if canonical_json(result.to_dict()) != canonical_json(value):
                raise ValueError
            return result
        except (TypeError, ValueError, KeyError, AttributeError):
            raise ValueError("invalid serialized GitHub Issue snapshot") from None

    @property
    def digest(self) -> str:
        return content_digest(self.to_dict())


@dataclass(frozen=True, slots=True)
class _IssueClientConfig:
    repository_full_name: str
    repository_id: int
    transport_descriptor: Mapping[str, Any]


class GitHubIssueClient:
    """GET-only client for one fixed GitHub repository and immutable policy."""

    def __init__(self, repository_full_name: str, repository_id: int, transport: Any) -> None:
        _repository(repository_full_name)
        _positive(repository_id)
        if (
            not callable(getattr(transport, "request", None))
            or not isinstance(transport.descriptor, Mapping)
        ):
            raise TypeError("Issue transport must implement the reviewed request contract")
        canonical_json(transport.descriptor)
        self._config = _IssueClientConfig(
            repository_full_name, repository_id, freeze_json(transport.descriptor),
        )
        self._transport = transport

    def __setattr__(self, name: str, value: Any) -> None:
        if name in {"_config", "_transport"} and hasattr(self, name):
            raise AttributeError("GitHub Issue client policy is immutable")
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
            "version": "aetheros.github-issue.v1", "origin": "https://api.github.com",
            "repository_full_name": self.repository_full_name, "repository_id": self.repository_id,
            "transport": self._config.transport_descriptor,
            "reads": ("repository", "issue"), "writes": (), "automatic_retries": 0,
            "title_bytes": MAX_ISSUE_TITLE_BYTES, "body_bytes": MAX_ISSUE_BODY_BYTES,
            "comments": False, "follow_links": False, "issue_text_is_authority": False,
        })

    @property
    def digest(self) -> str:
        return content_digest(self.descriptor)

    def _get(self, suffix: str):
        try:
            if canonical_json(self._transport.descriptor) != canonical_json(self._config.transport_descriptor):
                raise GitHubIssueError("github_issue_transport_policy_changed")
            response = self._transport.request("GET", "/repos/" + self.repository_full_name + suffix)
            if canonical_json(self._transport.descriptor) != canonical_json(self._config.transport_descriptor):
                raise GitHubIssueError("github_issue_transport_policy_changed")
            if (
                type(response) is not GitHubResponse or type(response.status) is not int
                or response.status != 200 or not isinstance(response.data, Mapping)
            ):
                raise GitHubIssueError("github_issue_request_rejected")
            return response.data
        except GitHubIssueError:
            raise
        except Exception:
            raise GitHubIssueError("github_issue_transport_uncertain") from None

    def _repo(self) -> None:
        value = self._get("")
        if (
            type(value.get("id")) is not int or value["id"] != self.repository_id
            or value.get("full_name") != self.repository_full_name
            or value.get("archived") is not False or value.get("disabled") is not False
            or value.get("has_issues") is not True
        ):
            raise GitHubIssueError("github_issue_repository_changed")

    def read(self, issue_number: int) -> GitHubIssueSnapshot:
        """Capture one Issue; a subsequent read is required to observe drift.

        A null GitHub body is represented by an empty string. Other selected
        fields are preserved exactly. Repository identity is checked on both
        sides of the read; this is an observation, not a remote transaction.
        """
        _positive(issue_number)
        self._repo()
        value = self._get("/issues/" + str(issue_number))
        try:
            expected_api = f"https://api.github.com/repos/{self.repository_full_name}"
            if (
                "pull_request" in value or value["number"] != issue_number
                or value["repository_url"] != expected_api
                or value["url"] != expected_api + "/issues/" + str(issue_number)
                or not isinstance(value["user"], Mapping)
            ):
                raise ValueError
            snapshot = GitHubIssueSnapshot(
                self.repository_full_name, self.repository_id, value["id"], value["number"],
                value["html_url"], value["title"], "" if value["body"] is None else value["body"],
                value["state"], value["user"]["id"], value["user"]["login"],
                value["created_at"], value["updated_at"], value["locked"],
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            raise GitHubIssueError("github_issue_snapshot_rejected") from None
        self._repo()
        return snapshot
