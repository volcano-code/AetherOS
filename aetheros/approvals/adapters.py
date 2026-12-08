"""Offline views of existing exact reviews; these adapters never execute them."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
import difflib
from types import MappingProxyType
from typing import Any

from aetheros.ledger import ConcurrentAppendError
from aetheros.ledger.models import freeze_json
from aetheros.security.approval import ApprovalRequest, ApprovalStatus
from aetheros.tasks.github_delivery import GitHubDeliveryService
from aetheros.tasks.test_execution import TestExecutionService
from aetheros.tasks.workspace import WorkspaceTaskService
from aetheros.tasks.workspace_recovery import WorkspaceReviewRecovery


@dataclass(frozen=True, slots=True)
class ReviewSnapshot:
    proposal: Any
    summary: str
    details: Mapping[str, Any]
    decision: ApprovalRequest | None
    expected_heads: Mapping[str, str]

    def __post_init__(self):
        object.__setattr__(self, "details", freeze_json(self.details))
        object.__setattr__(self, "expected_heads", MappingProxyType(dict(self.expected_heads)))

    @property
    def request(self):
        return self.proposal.approval_request

    @property
    def expires_at(self):
        return self.proposal.action.expires_at


def _common(service, proposal):
    action = proposal.action
    task = service.tasks.get_task(action.scope.task_id)
    if task is None or task.user_id != action.scope.approver_id:
        raise ValueError("review owner does not match the source task")
    details = {
        "task_id": task.task_id, "goal": task.goal,
        "scope": asdict(action.scope), "tool": asdict(action.tool),
        "effect_id": action.effect_id, "action_arguments": action.copy_arguments(),
        "decision_only": True,
    }
    if action.admission_digest is not None:
        details["admission_digest"] = action.admission_digest
    return details


def _decision(events, event_type):
    values = [event.payload for event in events if event.event_type == event_type]
    if not values:
        return None
    if len(values) != 1:
        raise ValueError("ambiguous original decision")
    value = values[0]
    return ApprovalRequest(
        value["request_id"], value["user_id"], value["action_digest"],
        ApprovalStatus(value["status"]), value["decided_by"],
    )


class _Adapter:
    """Only the host constructs and supplies adapters to the application."""

    @property
    def store(self):
        return self.service.tasks.store

    @property
    def actor_id(self):
        return self.service.tasks.actor_id

    def plan_decision(self, snapshot, approval):
        return self.service.plan_decision(snapshot.proposal, approval)


class WorkspaceApprovalAdapter(_Adapter):
    kind = "workspace"

    def __init__(self, service: WorkspaceTaskService):
        if not isinstance(service, WorkspaceTaskService):
            raise TypeError("workspace adapter requires its production service")
        self.service = service
        self.recovery = WorkspaceReviewRecovery(service)

    @property
    def workspace_roots(self):
        return (self.service.client.workspace.root,)

    def snapshot(self, reference: str) -> ReviewSnapshot:
        restored = self.recovery.restore(reference)
        proposal = restored.proposal
        task, events, effect_head = self.service._review_snapshot(proposal)
        decisions = [event for event in events if event.event_type == "workspace.approval_decided"]
        if bool(decisions) != restored.decision_recorded:
            raise ConcurrentAppendError("decision changed during review read")
        if decisions:
            self.service._decision_event(proposal, restored.approval, events)
        preview = proposal.preview
        details = _common(self.service, proposal)
        details.update({
            "workspace": self.service.client.workspace.to_dict(),
            "path": preview.edit.path, "diff": preview.unified_diff,
            "replacement": preview.edit.replacement,
            "before_digest": preview.before_digest, "after_digest": preview.after_digest,
            "source_review_digest": restored.artifact_digest,
        })
        return ReviewSnapshot(
            proposal, "Edit " + preview.edit.path, details,
            restored.approval if restored.decision_recorded else None,
            {**self.service._require_capability(task.user_id, action=proposal.action).expected_heads,
             self.service.tasks.stream_id(task.task_id): events[-1].event_hash,
             proposal.action.stream_id: effect_head},
        )


class TestApprovalAdapter(_Adapter):
    kind = "test"

    def __init__(self, service: TestExecutionService):
        if not isinstance(service, TestExecutionService):
            raise TypeError("test adapter requires its production service")
        self.service = service

    @property
    def workspace_roots(self):
        return (self.service.workspace.root,)

    def snapshot(self, reference: str) -> ReviewSnapshot:
        proposal = self.service.restore(reference)
        events, heads = self.service._pending(proposal)
        details = _common(self.service, proposal)
        details.update({
            "command_id": proposal.action.arguments["command_id"],
            "snapshot": proposal.snapshot.to_dict(), "backend": proposal.backend,
            "snapshot_digest": proposal.snapshot.digest, "backend_digest": proposal.backend_digest,
        })
        return ReviewSnapshot(
            proposal, "Run isolated Python tests", details,
            _decision(events, "test.decision_recorded"), heads,
        )


class GitHubApprovalAdapter(_Adapter):
    kind = "github"

    def __init__(self, service: GitHubDeliveryService):
        if not isinstance(service, GitHubDeliveryService):
            raise TypeError("GitHub adapter requires its production service")
        self.service = service

    @property
    def workspace_roots(self):
        return (self.service.tests.workspace.root,)

    def snapshot(self, reference: str) -> ReviewSnapshot:
        proposal = self.service.restore(reference)
        events, heads = self.service._pending(proposal)
        plan = proposal.plan
        details = _common(self.service, proposal)
        details.update({
            "plan": plan.to_dict(), "plan_digest": plan.digest,
            "source_review_digest": proposal.review_digest,
            "source": proposal.action.arguments["source"],
            "head_branch": plan.head_branch, "commit_sha": plan.commit_sha,
            "tree_sha": plan.tree_sha, "draft": True,
            "diff": "".join(difflib.unified_diff(
                plan.original.content.splitlines(keepends=True),
                plan.replacement.splitlines(keepends=True),
                fromfile="a/" + plan.path, tofile="b/" + plan.path,
            )),
        })
        return ReviewSnapshot(
            proposal, "Create draft PR in " + plan.base.repository_full_name, details,
            _decision(events, "github.decision_recorded"), heads,
        )
