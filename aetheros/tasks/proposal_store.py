"""Recover one private model candidate without resending or granting authority.

Use a private host directory outside the workspace. Files contain plaintext
replacement code and need the same retention and encryption as review artifacts.
"""

from __future__ import annotations

from pathlib import Path

from aetheros.delivery.artifacts import DeliveryArtifactError, DeliveryArtifactStore
from aetheros.effects.gateway import content_digest
from aetheros.harness import HarnessSpec
from aetheros.ledger import GENESIS_HASH, LedgerEvent, SQLiteEventStore
from aetheros.ledger.models import canonical_json
from aetheros.workspaces.files import WorkspaceEdit
from .github_issue import GitHubIssueService
from .model_proposal import ProposalContext
from .orchestrator import TaskOrchestrator


class CandidateStoreError(RuntimeError):
    """The ledger and private candidate could not be verified."""


def _payload(reservation: LedgerEvent, task_origin: str, issue_head: str, edit: WorkspaceEdit):
    # Bind the immutable task origin, not its head: completed rounds can still
    # supply the first candidate as data for a separately authorized repair.
    return {
        "version": "aetheros.candidate.v1", "reservation": reservation.event_hash,
        "task_origin": task_origin, "issue_head": issue_head, "edit": edit.to_dict(),
    }


class CandidateStore:
    """Persist before settlement. An orphan file alone can never be recovered."""

    def __init__(self, root: Path | str) -> None:
        try:
            self._artifacts = DeliveryArtifactStore(root)
        except DeliveryArtifactError:
            raise CandidateStoreError("unsafe candidate root") from None

    @property
    def root(self) -> Path:
        return self._artifacts.root

    def save(
        self, reservation: LedgerEvent, task_origin: str, issue_head: str, edit: WorkspaceEdit,
    ) -> str:
        try:
            return self._artifacts.save(
                reservation.payload["execution_id"], _payload(reservation, task_origin, issue_head, edit),
            )
        except DeliveryArtifactError:
            raise CandidateStoreError("private candidate unavailable") from None

    def recover(
        self, store: SQLiteEventStore, context: ProposalContext, *, user_id: str, harness: HarnessSpec,
    ) -> WorkspaceEdit:
        """Read-only. Preparing an approval must separately guard current state."""
        from .proposal_run import proposal_stream_id

        tasks = store.verify_stream(TaskOrchestrator.stream_id(context.task_id))
        task = TaskOrchestrator._project_task(tasks)
        run = store.verify_stream(proposal_stream_id(context.task_id))
        if (
            task is None or task.task_id != context.task_id or task.user_id != user_id
            or task.harness_digest != harness.digest or len(run) != 2
        ):
            raise CandidateStoreError("candidate owner, task or attempt mismatch")
        reservation, terminal = run
        descriptor, result = reservation.payload, terminal.payload
        if (
            reservation.event_type != "model.proposal_reserved"
            or terminal.event_type != "model.proposal_settled"
            or reservation.actor_id != "proposal-host" or terminal.actor_id != "proposal-host"
            or type(descriptor.get("version")) is not int or descriptor["version"] != 1
            or descriptor.get("context_digest") != context.digest
            or descriptor.get("harness_digest") != harness.digest
            or descriptor.get("route") != harness.model_route
            or result.get("status") != "accepted" or result.get("reason") != "valid_candidate"
            or not result.get("candidate_artifact_digest")
            or any(canonical_json(result.get(k)) != canonical_json(v) for k, v in descriptor.items())
        ):
            raise CandidateStoreError("no matching settled candidate")
        issue = store.verify_stream(GitHubIssueService.stream_id(context.task_id))
        issue_head = issue[-1].event_hash if issue else GENESIS_HASH
        try:
            artifact = self._artifacts.load(
                descriptor["execution_id"], expected_digest=result["candidate_artifact_digest"],
            )
            edit = WorkspaceEdit.from_dict(artifact.payload["edit"])
        except (DeliveryArtifactError, KeyError, TypeError, ValueError):
            raise CandidateStoreError("candidate missing or invalid") from None
        expected = _payload(reservation, tasks[0].event_hash, issue_head, edit)
        if (
            canonical_json(artifact.payload) != canonical_json(expected)
            or edit.path != context.path or edit.expected_sha256 != context.source_sha256
            or not edit.replacement.strip() or edit.replacement == context.source
            or content_digest(edit.to_dict()) != result.get("candidate_digest")
        ):
            raise CandidateStoreError("candidate source or edit mismatch")
        return edit
