"""Immutable GitHub Issue association with an atomically created local task.

Source snapshots remain private untrusted material. Owner, goal and Harness
come from the trusted host. Intake grants no execution or publication permit.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import re
from uuid import uuid4

from aetheros.delivery.artifacts import DeliveryArtifactStore
from aetheros.effects.gateway import content_digest
from aetheros.harness import HarnessSpec
from aetheros.integrations.github.issues import GitHubIssueClient, GitHubIssueSnapshot
from aetheros.integrations.github.connector import _repository
from aetheros.ledger import EventAppend, GENESIS_HASH
from aetheros.ledger.models import canonical_json, freeze_json
from aetheros.tasks.orchestrator import TaskExecutionError, TaskOrchestrator
from aetheros.testing.evidence import canonical_run_id

_HEX = re.compile(r"[0-9a-f]{64}\Z")
_REFERENCE_FIELDS = {
    "version", "task_id", "user_id", "harness_digest", "goal_digest", "repository_full_name",
    "repository_id", "issue_id", "issue_number", "issue_url", "issue_digest", "client_digest",
    "artifact_id", "artifact_digest", "stream_id", "ledger_head",
}


def _identifier(value: str) -> None:
    if (
        type(value) is not str or not value.strip() or len(value) > 256
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise ValueError("Issue task identifiers must be bounded host strings")


def validate_issue_reference(value: Mapping) -> None:
    """Validate the closed metadata schema without loading files or using HTTP."""
    try:
        if (
            not isinstance(value, Mapping) or set(value) != _REFERENCE_FIELDS
            or type(value["version"]) is not int or value["version"] != 1
        ):
            raise ValueError
        for name in ("task_id", "user_id"):
            _identifier(value[name])
        _repository(value["repository_full_name"])
        canonical_run_id(value["artifact_id"])
        for name in ("harness_digest", "goal_digest", "issue_digest", "client_digest",
                     "artifact_digest", "ledger_head"):
            if type(value[name]) is not str or _HEX.fullmatch(value[name]) is None:
                raise ValueError
        for name in ("repository_id", "issue_id", "issue_number"):
            if type(value[name]) is not int or not 1 <= value[name] <= 2**63 - 1:
                raise ValueError
        if (
            value["issue_url"] != (f"https://github.com/{value['repository_full_name']}"
                                   f"/issues/{value['issue_number']}")
            or value["stream_id"] != "github-issue:" + value["task_id"]
        ):
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ValueError("invalid GitHub Issue binding reference") from None


@dataclass(frozen=True, slots=True)
class GitHubIssueBinding:
    task_id: str
    user_id: str
    harness_digest: str
    goal_digest: str
    issue: GitHubIssueSnapshot
    client_digest: str
    artifact_id: str
    artifact_digest: str
    ledger_head: str

    def __post_init__(self) -> None:
        _identifier(self.task_id)
        _identifier(self.user_id)
        canonical_run_id(self.artifact_id)
        for value in (self.harness_digest, self.goal_digest, self.client_digest,
                      self.artifact_digest, self.ledger_head):
            if type(value) is not str or _HEX.fullmatch(value) is None:
                raise ValueError("invalid Issue binding digest")
        if type(self.issue) is not GitHubIssueSnapshot or self.issue.state != "open":
            raise ValueError("an Issue task must bind an originally open Issue")

    @property
    def stream_id(self) -> str:
        return "github-issue:" + self.task_id

    @property
    def reference(self):
        """Closed metadata only; suitable for a delivery action's arguments."""
        return freeze_json({
            "version": 1, "task_id": self.task_id, "user_id": self.user_id,
            "harness_digest": self.harness_digest, "goal_digest": self.goal_digest,
            "repository_full_name": self.issue.repository_full_name,
            "repository_id": self.issue.repository_id, "issue_id": self.issue.issue_id,
            "issue_number": self.issue.number, "issue_url": self.issue.url,
            "issue_digest": self.issue.digest, "client_digest": self.client_digest,
            "artifact_id": self.artifact_id, "artifact_digest": self.artifact_digest,
            "stream_id": self.stream_id, "ledger_head": self.ledger_head,
        })

    @property
    def digest(self) -> str:
        return content_digest(self.reference)


class GitHubIssueService:
    """Trusted-host, read-only source intake and atomic task association."""

    def __init__(
        self, tasks: TaskOrchestrator, artifacts: DeliveryArtifactStore,
        client: GitHubIssueClient,
    ) -> None:
        self.tasks = tasks
        self.artifacts = artifacts
        self.client = client

    @staticmethod
    def stream_id(task_id: str) -> str:
        _identifier(task_id)
        return "github-issue:" + task_id

    @staticmethod
    def _payload(task_id, user_id, harness_digest, goal_digest, client_digest, issue):
        return {
            "version": 1, "task_id": task_id, "user_id": user_id,
            "harness_digest": harness_digest, "goal_digest": goal_digest,
            "client_digest": client_digest, "issue": issue.to_dict(),
        }

    @staticmethod
    def _reference(task_id, user_id, harness_digest, goal_digest, client_digest,
                   issue, artifact_id, artifact_digest):
        return {
            "version": 1, "task_id": task_id, "user_id": user_id,
            "harness_digest": harness_digest, "goal_digest": goal_digest,
            "client_digest": client_digest, "issue_digest": issue.digest,
            "repository_full_name": issue.repository_full_name,
            "repository_id": issue.repository_id, "issue_id": issue.issue_id,
            "issue_number": issue.number, "issue_url": issue.url,
            "artifact_id": artifact_id, "artifact_digest": artifact_digest,
        }

    def create_task(
        self, issue_number: int, *, user_id: str, goal: str, harness: HarnessSpec,
        task_id: str | None = None,
    ) -> GitHubIssueBinding:
        """Create task and association together; perform no provider mutation.

        Failure after artifact publication may leave an unreferenced private
        file. A caller who loses the commit acknowledgement must read the same
        task ID, not infer absence or create an automatic replacement task.
        """
        task_id = str(uuid4()) if task_id is None else task_id
        _, events, heads = self._stage_task(
            issue_number, user_id=user_id, goal=goal, harness=harness, task_id=task_id,
        )
        self.tasks.store.append_batch(events, expected_heads=heads)
        return self.read(task_id)

    def _stage_task(self, issue_number, *, user_id, goal, harness, task_id):
        """Stage the immutable source so a parent can join the creation transaction."""
        _identifier(task_id)
        _identifier(user_id)
        if (
            type(goal) is not str or not goal.strip() or len(goal.encode("utf-8")) > 16384
            or type(harness) is not HarnessSpec
        ):
            raise ValueError("Issue task requires a bounded explicit host goal and Harness")
        task_stream = self.tasks.stream_id(task_id)
        source_stream = self.stream_id(task_id)
        if self.tasks.store.verify_stream(task_stream) or self.tasks.store.verify_stream(source_stream):
            raise TaskExecutionError("Issue task identity is already in use")
        reader = self.client
        client_digest = reader.digest
        issue = reader.read(issue_number)
        if (
            type(issue) is not GitHubIssueSnapshot or issue.state != "open"
            or issue.number != issue_number
            or issue.repository_full_name != reader.repository_full_name
            or issue.repository_id != reader.repository_id
            or reader.digest != client_digest or self.client.digest != client_digest
        ):
            raise TaskExecutionError("Issue intake requires an open source under unchanged policy")
        artifact_id = str(uuid4())
        goal_digest = content_digest(goal)
        payload = self._payload(task_id, user_id, harness.digest, goal_digest, client_digest, issue)
        artifact_digest = self.artifacts.save(artifact_id, payload)
        verified = self.artifacts.load(artifact_id, expected_digest=artifact_digest)
        if canonical_json(verified.payload) != canonical_json(payload):
            raise TaskExecutionError("Issue artifact changed during intake")
        reference = self._reference(
            task_id, user_id, harness.digest, goal_digest, client_digest,
            issue, artifact_id, artifact_digest,
        )
        return issue, [
            EventAppend(
                task_stream, "task.created", user_id,
                {"task_id": task_id, "user_id": user_id, "goal": goal, "harness_digest": harness.digest},
                event_id="task-created:" + task_id,
            ),
            EventAppend(source_stream, "github.issue_bound", self.tasks.actor_id, reference),
        ], {task_stream: GENESIS_HASH, source_stream: GENESIS_HASH}

    def read(self, task_id: str) -> GitHubIssueBinding:
        """Read and verify the original binding without contacting GitHub."""
        events = self.tasks.store.verify_stream(self.stream_id(task_id))
        if len(events) != 1 or events[0].event_type != "github.issue_bound":
            raise TaskExecutionError("task lacks one immutable GitHub Issue association")
        reference = events[0].payload
        try:
            if type(reference["version"]) is not int or reference["version"] != 1:
                raise ValueError
            artifact = self.artifacts.load(reference["artifact_id"],
                                           expected_digest=reference["artifact_digest"])
            payload = artifact.payload
            issue = GitHubIssueSnapshot.from_dict(payload["issue"])
            binding = GitHubIssueBinding(
                task_id, payload["user_id"], payload["harness_digest"], payload["goal_digest"],
                issue, payload["client_digest"], reference["artifact_id"], artifact.digest,
                events[0].event_hash,
            )
            expected_payload = self._payload(
                task_id, binding.user_id, binding.harness_digest, binding.goal_digest,
                binding.client_digest, issue,
            )
            expected_reference = self._reference(
                task_id, binding.user_id, binding.harness_digest, binding.goal_digest,
                binding.client_digest, issue, binding.artifact_id, binding.artifact_digest,
            )
            task_events = self.tasks.store.verify_stream(self.tasks.stream_id(task_id))
            task = self.tasks._project_task(task_events)
            if (
                canonical_json(payload) != canonical_json(expected_payload)
                or canonical_json(reference) != canonical_json(expected_reference)
                or not task_events or task_events[0].event_type != "task.created"
                or task_events[0].event_id != "task-created:" + task_id
                or task_events[0].actor_id != binding.user_id or task is None
                or task.task_id != task_id or task.user_id != binding.user_id
                or task.harness_digest != binding.harness_digest
                or content_digest(task.goal) != binding.goal_digest
                or canonical_json(task_events[0].payload) != canonical_json({
                    "task_id": task_id, "user_id": binding.user_id, "goal": task.goal,
                    "harness_digest": binding.harness_digest,
                })
            ):
                raise ValueError
            return binding
        except (KeyError, ValueError, TypeError, AttributeError):
            raise TaskExecutionError("GitHub Issue association is corrupt or misbound") from None

    def verify_current(self, binding: GitHubIssueBinding) -> GitHubIssueSnapshot:
        """Observe exact unchanged open source; never update the binding.

        GitHub Issue edits are not atomic with delivery. A successful check is
        an observation at this boundary, not a permanent source lock.
        """
        if type(binding) is not GitHubIssueBinding:
            raise TypeError("Issue verification requires a typed persisted binding")
        stored = self.read(binding.task_id)
        if canonical_json(stored.reference) != canonical_json(binding.reference):
            raise TaskExecutionError("Issue binding differs from its durable source")
        reader = self.client
        if (
            reader.digest != binding.client_digest
            or reader.repository_id != binding.issue.repository_id
            or reader.repository_full_name != binding.issue.repository_full_name
        ):
            raise TaskExecutionError("Issue reader policy differs from the bound source")
        current = reader.read(binding.issue.number)
        if (
            type(current) is not GitHubIssueSnapshot or current.state != "open"
            or current.digest != binding.issue.digest
            or reader.digest != binding.client_digest or self.client.digest != binding.client_digest
        ):
            raise TaskExecutionError("GitHub Issue changed since task intake")
        return current
