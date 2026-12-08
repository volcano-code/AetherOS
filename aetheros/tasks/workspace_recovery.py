"""Restore exact pending reviews without replaying in-flight effects.

The artifact is evidence, not authority. A new host must independently supply
its expected workspace and current capability admission before reopening a
worker correlation. Restoring a review never runs the worker.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from aetheros.capabilities import CapabilityRegistry
from aetheros.effects.gateway import DispatchDenied
from aetheros.integrations.hermes.workspace_client import (
    WorkspaceWorkerClient,
    WorkspaceWorkerConfig,
)
from aetheros.ledger import ConcurrentAppendError
from aetheros.security.approval import ApprovalRequest, ApprovalStatus
from aetheros.tasks.models import TaskState
from aetheros.tasks.orchestrator import TaskExecutionError, TaskOrchestrator
from aetheros.tasks.workspace import WorkspaceTaskProposal, WorkspaceTaskService
from aetheros.tasks.workspace_review_store import WorkspaceReviewStore
from aetheros.workspaces.files import ScopedWorkspace, WorkspaceSpec


@dataclass(frozen=True, slots=True)
class RestoredWorkspaceReview:
    proposal: WorkspaceTaskProposal
    approval: ApprovalRequest
    decision_recorded: bool
    artifact_digest: str


class WorkspaceReviewRecovery:
    """Read WAITING_APPROVAL reviews with a fresh, unpermitted effect intent."""

    def __init__(
        self, service: WorkspaceTaskService, artifact_store: WorkspaceReviewStore | None = None,
    ) -> None:
        if artifact_store is not None and artifact_store.root != service.review_store.root:
            raise ValueError("recovery must use the service's configured artifact store")
        self.service = service
        self.artifacts = service.review_store

    @staticmethod
    def _load(tasks, artifacts, task_id):
        events = tasks.store.verify_stream(tasks.stream_id(task_id))
        task = tasks._project_task(events)
        if task is None or task.state is not TaskState.WAITING_APPROVAL:
            raise TaskExecutionError("only WAITING_APPROVAL tasks can be restored as reviews")
        saved = [event for event in events if event.event_type == "workspace.review_artifact_saved"]
        if len(saved) != 1:
            raise DispatchDenied("task lacks exactly one durable review artifact reference")
        evidence = saved[0].payload
        if evidence.get("task_id") != task_id:
            raise DispatchDenied("artifact reference belongs to another task")
        effect_id = evidence.get("effect_id")
        digest = evidence.get("artifact_digest")
        if not isinstance(effect_id, str) or not isinstance(digest, str):
            raise DispatchDenied("invalid durable review artifact reference")
        artifact = artifacts.load_record(effect_id, expected_digest=digest)
        if artifact.workspace is None or artifact.proposal.task_id != task_id:
            raise DispatchDenied("artifact lacks the original task/workspace identity")
        return events, artifact

    @classmethod
    def reopen(
        cls,
        tasks: TaskOrchestrator,
        artifacts: WorkspaceReviewStore,
        task_id: str,
        *,
        capabilities: CapabilityRegistry,
        expected_workspace: WorkspaceSpec,
        hermes_root: Path,
        python_executable: Path,
        timeout_seconds: float = 10.0,
    ) -> WorkspaceReviewRecovery:
        """Construct a new client from verified evidence and independent host policy.

        ``expected_workspace`` must come from the host's saved configuration,
        retaining its original device/inode. ``capabilities`` must already trust
        that exact manifest under current host policy. A durable registry must
        already contain the original exact pin; restoration never creates or
        migrates durable authority. The legacy in-memory path can re-pin only
        a manifest separately admitted by its trusted host.
        """
        events, artifact = cls._load(tasks, artifacts, task_id)
        workspace = artifact.workspace
        if workspace != expected_workspace:
            raise DispatchDenied("stored workspace differs from the host's expected workspace")
        ScopedWorkspace(workspace).validate_identity()
        client = WorkspaceWorkerClient(
            WorkspaceWorkerConfig(hermes_root, python_executable, workspace, timeout_seconds),
            session_id=artifact.proposal.action.scope.hermes_session_id,
        )
        if capabilities.durable:
            snapshot = capabilities.admission_snapshot(
                client.session_id, workspace.manifest.plugin_id,
                owner_id=artifact.proposal.action.scope.approver_id,
            )
            if (
                snapshot.pin.manifest_digest != workspace.manifest.digest
                or snapshot.binding_digest != artifact.proposal.action.admission_digest
            ):
                raise DispatchDenied("recovery cannot replace the original capability admission")
        else:
            capabilities.pin(client.session_id, workspace.manifest)
        service = WorkspaceTaskService(tasks, client, capabilities, review_store=artifacts)
        recovery = cls(service)
        recovery._restore(task_id, events, artifact)
        return recovery

    def persist(self, proposal: WorkspaceTaskProposal) -> str:
        """Compatibility check: prepare() now commits the reference intrinsically."""
        _, events, _ = self.service._review_snapshot(proposal)
        saved = next(event for event in events if event.event_type == "workspace.review_artifact_saved")
        return str(saved.payload["artifact_digest"])

    def record_decision(self, proposal: WorkspaceTaskProposal, approval: ApprovalRequest) -> None:
        self.service.record_decision(proposal, approval)

    def restore(self, task_id: str) -> RestoredWorkspaceReview:
        events, artifact = self._load(self.service.tasks, self.artifacts, task_id)
        return self._restore(task_id, events, artifact)

    def _restore(self, task_id, events, artifact) -> RestoredWorkspaceReview:
        proposal = artifact.proposal
        _, _, effect_hash = self.service._review_snapshot(proposal, events=events, artifact=artifact)
        request = proposal.approval_request
        decisions = [event for event in events if event.event_type == "workspace.approval_decided"]
        if len(decisions) > 1:
            raise DispatchDenied("task has multiple approval decisions")
        if decisions:
            payload = decisions[0].payload
            try:
                status = ApprovalStatus(payload.get("decision"))
            except ValueError:
                raise DispatchDenied("invalid durable approval decision") from None
            request = ApprovalRequest(
                request.request_id, request.user_id, request.action_digest,
                status, payload.get("decided_by"),
            )
            # Reuse the exact request/actor/action and immutable-decision checks.
            self.service._decision_event(proposal, request, events)
        # Reject an intervening decision/claim or effect change. A caller must
        # revalidate on execute regardless; a returned review is never a permit.
        task_events = self.service.tasks.store.verify_stream(self.service.tasks.stream_id(task_id))
        effect_events = self.service.tasks.store.verify_stream(proposal.action.stream_id)
        if (
            not task_events or task_events[-1].event_hash != events[-1].event_hash
            or not effect_events or effect_events[-1].event_hash != effect_hash
        ):
            raise ConcurrentAppendError("review changed while it was being restored")
        return RestoredWorkspaceReview(proposal, request, bool(decisions), artifact.digest)
