"""Reviewable workspace tool tasks over the existing task/effect ledger.

The trusted host may supply an edit or a validated model candidate for review.
This service is not an LLM planner. Hermes remains the only Agent runtime; the
one-shot child here executes a single registry tool, without a model loop.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path
from typing import Any, TYPE_CHECKING
from uuid import uuid4

from aetheros.capabilities import CapabilityRegistry
from aetheros.effects import EffectStatus
from aetheros.effects.coordinator import _snapshot_from_events
from aetheros.effects.gateway import (
    DispatchDenied,
    DispatchGateway,
    DispatchOutcomeUnknown,
    DispatchScope,
    PreparedDispatch,
    ToolIdentity,
    content_digest,
)
from aetheros.harness import HarnessSpec
from aetheros.integrations.hermes.workspace_client import (
    WorkspaceWorkerClient,
    classify_workspace_result,
)
from aetheros.ledger import EventAppend, GENESIS_HASH
from aetheros.ledger.models import canonical_json, freeze_json
from aetheros.security.approval import ApprovalRequest, ApprovalStatus
from aetheros.security.decision import DecisionWritePlan
from aetheros.tasks.github_issue import GitHubIssueService
from aetheros.tasks.model_proposal import ProposalContext
from aetheros.tasks.models import Task, TaskState, transition
from aetheros.tasks.orchestrator import (
    TaskExecutionError,
    TaskExecutionUnknown,
    TaskNotFoundError,
    TaskOrchestrator,
)
from aetheros.tasks.workspace_lease import LeaseScope, WorkspaceLeaseCoordinator
from aetheros.workspaces.fencing import WorkspaceFenceStore
from aetheros.workspaces.files import (
    WORKSPACE_SCHEMA,
    WORKSPACE_TOOL_NAME,
    ScopedWorkspace,
    WorkspaceEdit,
    WorkspacePreview,
)

if TYPE_CHECKING:
    from aetheros.tasks.workspace_review_store import WorkspaceReviewStore


@dataclass(frozen=True, slots=True)
class WorkspaceTaskProposal:
    action: PreparedDispatch
    preview: WorkspacePreview

    @property
    def task_id(self) -> str:
        return self.action.scope.task_id

    @property
    def approval_request(self) -> ApprovalRequest:
        return ApprovalRequest(
            f"workspace-approval:{self.action.effect_id}",
            self.action.scope.approver_id,
            self.action.action_digest,
        )


@dataclass(frozen=True, slots=True)
class WorkspaceTaskResult:
    task: Task
    effect_id: str
    status: str
    result: Mapping[str, Any]


class WorkspaceTaskService:
    """One reviewed text replacement per task in a host-configured workspace.

    Approval receipts are internal trusted-host inputs, not authenticated web
    requests. Durable capability admission is checked at atomic claim/consume;
    revocation after consumption does not promise cancellation of in-flight work.
    Raw source, proposed replacement and unified diff stay out of the ledger.
    """

    def __init__(
        self,
        tasks: TaskOrchestrator,
        client: WorkspaceWorkerClient,
        capabilities: CapabilityRegistry,
        *,
        review_store: WorkspaceReviewStore,
        fence_store: WorkspaceFenceStore | None = None,
        owner_id: str | None = None,
        lease_ttl_seconds: float = 30,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.tasks = tasks
        self.client = client
        self.capabilities = capabilities
        self.review_store = review_store
        self.fences = fence_store or WorkspaceFenceStore(review_store.root / "worker-fences")
        self.owner_id = owner_id or str(uuid4())
        self.lease_ttl_seconds = lease_ttl_seconds
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self.leases = WorkspaceLeaseCoordinator(tasks.store, clock=self._clock)
        if capabilities.durable:
            if capabilities.store is not tasks.store:
                raise ValueError("durable capabilities must use the task Ledger connection")
            roots = [capabilities.artifacts.root]
            if tasks.store.database != ":memory:":
                roots.append(Path(tasks.store.database).resolve())
            if any(root == client.workspace.root or root.is_relative_to(client.workspace.root)
                   for root in roots):
                raise ValueError("capability authority must be outside the editable workspace")

    def _require_capability(self, owner_id: str, *, action: PreparedDispatch | None = None):
        manifest = self.client.workspace.manifest
        snapshot = self.capabilities.admission_snapshot(
            self.client.session_id, manifest.plugin_id, owner_id=owner_id,
        )
        pin = snapshot.pin
        if pin.manifest_digest != manifest.digest or pin.version != manifest.version:
            raise DispatchDenied("worker workspace does not match the reviewed capability pin")
        if action is not None and action.admission_digest != snapshot.binding_digest:
            raise DispatchDenied("workspace action belongs to another capability admission")
        return snapshot

    def _tool(self) -> ToolIdentity:
        return ToolIdentity(
            WORKSPACE_TOOL_NAME, content_digest(WORKSPACE_SCHEMA),
            self.client.workspace.manifest.digest,
        )

    def _gateway(self, action: PreparedDispatch, *, guard=None) -> DispatchGateway:
        return DispatchGateway(
            self.tasks.store, action.scope, clock=self._clock, guard=guard,
            admission_digest=action.admission_digest,
            admission_guard=(lambda: self._require_capability(
                action.scope.approver_id, action=action,
            ).expected_heads) if action.admission_digest is not None else None,
        )

    def _event(self, task_id, event_type, payload, *, actor_id=None) -> EventAppend:
        return EventAppend(
            stream_id=self.tasks.stream_id(task_id), event_type=event_type,
            actor_id=actor_id or self.tasks.actor_id, payload=payload,
        )

    def _state_event(self, task: Task, target: TaskState, *, actor_id=None, reason=None):
        next_task = transition(task, target)
        payload = {
            "task_id": task.task_id, "from_state": task.state.value,
            "to_state": next_task.state.value,
        }
        if reason is not None:
            payload["reason_code"] = reason
        return self._event(task.task_id, "task.state_changed", payload, actor_id=actor_id)

    def prepare(
        self,
        task_id: str,
        *,
        harness: HarnessSpec,
        path: str,
        replacement: str,
        expires_at: datetime,
    ) -> WorkspaceTaskProposal:
        return self._prepare(
            task_id, harness=harness, path=path, replacement=replacement, expires_at=expires_at,
        )

    def prepare_candidate(
        self, context: ProposalContext, candidate: WorkspaceEdit, *,
        harness: HarnessSpec, expires_at: datetime, workflow=None,
    ) -> WorkspaceTaskProposal:
        """Stage the exact accepted model edit for an independent owner decision."""
        if (
            type(context) is not ProposalContext or type(candidate) is not WorkspaceEdit
            or candidate.path != context.path or candidate.expected_sha256 != context.source_sha256
            or not candidate.replacement.strip() or candidate.replacement == context.source
        ):
            raise TaskExecutionError("candidate differs from the selected source or has no change")
        return self._prepare(
            context.task_id, harness=harness, path=candidate.path, replacement=candidate.replacement,
            expires_at=expires_at, context=context, workflow=workflow,
        )

    def _candidate_source_heads(
        self, task: Task, context: ProposalContext, preview: WorkspacePreview,
    ) -> dict[str, str]:
        from aetheros.tasks.proposal_run import proposal_stream_id

        if preview.before_digest != context.source_sha256:
            raise TaskExecutionError("workspace changed after the candidate source was selected")
        run_stream = proposal_stream_id(task.task_id)
        run = self.tasks.store.verify_stream(run_stream)
        if (
            len(run) != 2 or run[0].event_type != "model.proposal_reserved"
            or run[0].payload.get("context_digest") != context.digest
            or run[0].payload.get("harness_digest") != task.harness_digest
            or run[1].event_type != "model.proposal_settled"
            or run[1].payload.get("status") != "accepted"
            or run[1].payload.get("context_digest") != context.digest
            or run[1].payload.get("candidate_digest") != content_digest(preview.edit.to_dict())
        ):
            raise TaskExecutionError("workspace requires the exact accepted model candidate")
        heads = {run_stream: run[1].event_hash}
        # A standalone task may lack a GitHub intake stream. Guard its absence
        # too, so the review cannot race a change of source association.
        stream = GitHubIssueService.stream_id(task.task_id)
        events = self.tasks.store.verify_stream(stream)
        if not events:
            return {**heads, stream: GENESIS_HASH}
        source = events[0].payload
        if (
            len(events) != 1 or events[0].event_type != "github.issue_bound"
            or source.get("task_id") != task.task_id or source.get("user_id") != task.user_id
            or source.get("harness_digest") != task.harness_digest
            or source.get("goal_digest") != content_digest(task.goal)
            or source.get("issue_digest") != context.issue.digest
        ):
            raise TaskExecutionError("candidate does not match the task's bound Issue")
        return {**heads, stream: events[0].event_hash}

    def _prepare(
        self, task_id: str, *, harness: HarnessSpec, path: str, replacement: str,
        expires_at: datetime, context: ProposalContext | None = None, workflow=None,
    ) -> WorkspaceTaskProposal:
        events = self.tasks.store.verify_stream(self.tasks.stream_id(task_id))
        task = self.tasks._project_task(events)
        if task is None:
            raise TaskNotFoundError(task_id)
        if task.harness_digest != harness.digest:
            raise TaskExecutionError("workspace proposal must use the task's pinned Harness")
        if task.state not in {TaskState.CREATED, TaskState.PLANNED} or any(
            event.event_type in {"execution.started", "workspace.change_prepared"}
            for event in events
        ):
            raise TaskExecutionError("task already has an execution or proposal")
        admission = self._require_capability(task.user_id)
        preview = ScopedWorkspace(self.client.workspace).preview(path, replacement)
        from .repair_policy import edit_heads

        source_heads = edit_heads(self.tasks.store, task_id, self.client.workspace, context, workflow)
        source_heads.update(
            self._candidate_source_heads(task, context, preview) if context is not None else {}
        )
        execution_id = str(uuid4())
        scope = DispatchScope(
            principal_id=self.tasks.actor_id,
            approver_id=task.user_id,
            task_id=task.task_id,
            execution_id=execution_id,
            # A registry-worker correlation reference, explicitly not an
            # AIAgent conversation/session-database record.
            hermes_session_id=self.client.session_id,
            profile_id=f"workspace:{self.client.workspace.workspace_id}",
            harness_digest=harness.digest,
            origin="hermes.registry.workspace",
        )
        arguments = {"workspace_digest": self.client.workspace.digest, "edit": preview.edit.to_dict()}
        action = PreparedDispatch(
            str(uuid4()), scope, self._tool(), arguments, expires_at, admission.binding_digest,
        )
        gateway = self._gateway(action)
        gateway._validate(action)
        proposal = WorkspaceTaskProposal(action, preview)
        # Persist and fsync first. A crash here can leave an unreferenced private
        # artifact, but never a visible WAITING_APPROVAL task without its review.
        artifact_digest = self.review_store.save(proposal, workspace=self.client.workspace)
        admission = self._require_capability(task.user_id, action=action)
        pending = []
        if task.state is TaskState.CREATED:
            pending.append(self._state_event(task, TaskState.PLANNED))
            task = transition(task, TaskState.PLANNED)
        pending.append(self._state_event(task, TaskState.RUNNING))
        task = transition(task, TaskState.RUNNING)
        if context is not None:
            # Keep the existing closed change_prepared and recovery schemas.
            pending.append(self._event(task_id, "workspace.model_candidate_bound", {
                "version": 1, "task_id": task_id, "execution_id": execution_id,
                "effect_id": action.effect_id, "action_digest": action.action_digest,
                "context_digest": context.digest,
                "candidate_digest": content_digest(preview.edit.to_dict()),
            }))
        pending.extend([
            self._event(task_id, "execution.started", {
                "task_id": task_id,
                "execution_id": execution_id,
                "execution_kind": "workspace_tool",
                "worker_session_id": self.client.session_id,
                "harness_digest": harness.digest,
                "workspace_digest": self.client.workspace.digest,
            }),
            gateway.intent_event(action),
            self._event(task_id, "workspace.change_prepared", {
                "task_id": task_id,
                "execution_id": execution_id,
                "effect_id": action.effect_id,
                "action_digest": action.action_digest,
                "workspace_digest": self.client.workspace.digest,
                "worker_session_id": self.client.session_id,
                "preview_digest": content_digest(preview.unified_diff),
            }),
            self._event(task_id, "workspace.review_artifact_saved", {
                "task_id": task_id, "effect_id": action.effect_id,
                "action_digest": action.action_digest, "artifact_digest": artifact_digest,
            }),
            self._state_event(task, TaskState.WAITING_APPROVAL),
        ])
        self.tasks.store.append_batch(pending, expected_heads={
            **source_heads,
            **admission.expected_heads,
            self.tasks.stream_id(task_id): events[-1].event_hash,
            action.stream_id: GENESIS_HASH,
        })
        return proposal

    def _review_snapshot(self, proposal: WorkspaceTaskProposal, *, events=None, artifact=None):
        action = proposal.action
        scope = action.scope
        if events is None:
            events = self.tasks.store.verify_stream(self.tasks.stream_id(scope.task_id))
        task = self.tasks._project_task(events)
        if task is None:
            raise TaskNotFoundError(scope.task_id)
        if task.state is not TaskState.WAITING_APPROVAL:
            raise TaskExecutionError("workspace task is not waiting for this approval")
        expected_scope = DispatchScope(
            principal_id=self.tasks.actor_id, approver_id=task.user_id,
            task_id=task.task_id, execution_id=scope.execution_id,
            hermes_session_id=self.client.session_id,
            profile_id=f"workspace:{self.client.workspace.workspace_id}",
            harness_digest=task.harness_digest or "", origin="hermes.registry.workspace",
        )
        if scope != expected_scope or action.tool != self._tool():
            raise DispatchDenied("proposal identity does not match the host task and worker")
        if canonical_json(action.arguments) != canonical_json({
            "workspace_digest": self.client.workspace.digest,
            "edit": proposal.preview.edit.to_dict(),
        }):
            raise DispatchDenied("proposal preview and prepared action differ")
        if (
            proposal.preview.before_digest != proposal.preview.edit.expected_sha256
            or proposal.preview.after_digest != hashlib.sha256(
                proposal.preview.edit.replacement.encode("utf-8")
            ).hexdigest()
            or proposal.preview.workspace_digest != self.client.workspace.digest
        ):
            raise DispatchDenied("proposal display metadata does not match the approved edit")
        prepared = [event for event in events if event.event_type == "workspace.change_prepared"]
        if len(prepared) != 1:
            raise DispatchDenied("task must have exactly one durable workspace proposal")
        evidence = prepared[0].payload
        if (
            evidence.get("execution_id") != scope.execution_id
            or evidence.get("effect_id") != action.effect_id
            or evidence.get("action_digest") != action.action_digest
            or evidence.get("workspace_digest") != self.client.workspace.digest
            or evidence.get("worker_session_id") != self.client.session_id
            or evidence.get("preview_digest") != content_digest(proposal.preview.unified_diff)
        ):
            raise DispatchDenied("proposal does not match the task's durable evidence")
        if any(
            event.event_type in {"execution.completed", "execution.failed", "execution.unknown"}
            and event.payload.get("execution_id") == scope.execution_id for event in events
        ):
            raise TaskExecutionError("workspace execution already has a terminal outcome")
        self._require_capability(task.user_id, action=action)
        ScopedWorkspace(self.client.workspace).validate_identity()
        saved = [event for event in events if event.event_type == "workspace.review_artifact_saved"]
        if len(saved) != 1 or dict(saved[0].payload) != {
            "task_id": task.task_id, "effect_id": action.effect_id,
            "action_digest": action.action_digest,
            "artifact_digest": saved[0].payload.get("artifact_digest"),
        }:
            raise DispatchDenied("task must reference exactly one matching review artifact")
        digest = saved[0].payload.get("artifact_digest")
        if not isinstance(digest, str):
            raise DispatchDenied("task has an invalid review artifact digest")
        if artifact is None:
            artifact = self.review_store.load_record(action.effect_id, expected_digest=digest)
        if (
            artifact.digest != digest or artifact.proposal != proposal
            or artifact.workspace != self.client.workspace
        ):
            raise DispatchDenied("proposal differs from the exact durable review/workspace")
        effect_events = self.tasks.store.verify_stream(action.stream_id)
        if (
            len(effect_events) != 1
            or effect_events[0].event_type != "effect.intent_recorded"
            or effect_events[0].payload.get("effect_id") != action.effect_id
            or effect_events[0].payload.get("action_digest") != action.action_digest
        ):
            raise DispatchDenied("review recovery requires an unpermitted, undispatched intent")
        return task, events, effect_events[-1].event_hash

    def _validate_proposal(self, proposal: WorkspaceTaskProposal):
        task, events, _ = self._review_snapshot(proposal)
        return task, events[-1].event_hash

    @staticmethod
    def _decision_payload(proposal, approval):
        request = proposal.approval_request
        if (
            approval.request_id != request.request_id or approval.user_id != request.user_id
            or approval.decided_by != request.user_id
            or approval.action_digest != request.action_digest
            or approval.status not in {ApprovalStatus.APPROVED, ApprovalStatus.DENIED}
        ):
            raise DispatchDenied("a final owner decision must match this exact request and action")
        return {
            "task_id": proposal.task_id, "effect_id": proposal.action.effect_id,
            "request_id": approval.request_id, "action_digest": approval.action_digest,
            "decision": approval.status.value, "decided_by": approval.decided_by,
        }

    def _decision_event(self, proposal, approval, events):
        payload = self._decision_payload(proposal, approval)
        decisions = [event for event in events if event.event_type == "workspace.approval_decided"]
        if len(decisions) > 1:
            raise DispatchDenied("task has multiple durable owner decisions")
        if decisions:
            if dict(decisions[0].payload) != payload or decisions[0].actor_id != approval.decided_by:
                raise DispatchDenied("a different owner decision is already durable")
            return None
        return self._event(proposal.task_id, "workspace.approval_decided", payload,
                           actor_id=approval.decided_by)

    def plan_decision(self, proposal, approval) -> DecisionWritePlan:
        """Validate one exact decision and return its atomic write plan."""
        _, events, effect_hash = self._review_snapshot(proposal)
        event = self._decision_event(proposal, approval, events)
        if approval.status is ApprovalStatus.APPROVED:
            self._gateway(proposal.action).validate_approval(proposal.action, approval)
        return DecisionWritePlan(() if event is None else (event,), {
            **self._require_capability(
                proposal.action.scope.approver_id, action=proposal.action,
            ).expected_heads,
            self.tasks.stream_id(proposal.task_id): events[-1].event_hash,
            proposal.action.stream_id: effect_hash,
        })

    def record_decision(self, proposal, approval) -> None:
        """Persist one exact decision without dispatching or claiming the task."""
        plan = self.plan_decision(proposal, approval)
        if plan.events:
            self.tasks.store.append_batch(plan.events, expected_heads=plan.expected_heads)

    def execute(
        self, proposal: WorkspaceTaskProposal, approval: ApprovalRequest,
    ) -> WorkspaceTaskResult:
        task, events, effect_hash = self._review_snapshot(proposal)
        action = proposal.action
        scope = action.scope
        decision_event = self._decision_event(proposal, approval, events)
        claim = [] if decision_event is None else [decision_event]
        expected_heads = {
            **self._require_capability(task.user_id, action=action).expected_heads,
            self.tasks.stream_id(task.task_id): events[-1].event_hash,
            action.stream_id: effect_hash,
        }
        if approval.status is ApprovalStatus.DENIED:
            claim.extend([
                self._state_event(task, TaskState.CANCELLED, actor_id=task.user_id,
                                  reason="workspace_approval_denied"),
                self._event(task.task_id, "execution.failed", {
                    "task_id": task.task_id, "execution_id": scope.execution_id,
                    "error_type": "workspace_approval_denied", "effect_id": action.effect_id,
                }, actor_id=task.user_id),
            ])
            self.tasks.store.append_batch(claim, expected_heads=expected_heads)
            cancelled = self.tasks.get_task(task.task_id)
            assert cancelled is not None
            return WorkspaceTaskResult(cancelled, action.effect_id, "denied", freeze_json({
                "status": "denied", "code": "approval_denied",
            }))

        gateway = self._gateway(action)
        gateway.validate_approval(action, approval)
        lease_plan = self.leases.plan_acquire(
            LeaseScope(task.task_id, scope.execution_id, action.effect_id,
                       action.action_digest, self.client.workspace.digest),
            owner_id=self.owner_id, ttl_seconds=self.lease_ttl_seconds,
        )
        lease = lease_plan.lease
        fence = self.fences.new_token(
            self.client.workspace, effect_id=action.effect_id,
            action_digest=action.action_digest, arguments_digest=content_digest(action.arguments),
            owner_id=lease.owner_id, epoch=lease.epoch,
        )
        claim.extend([
            self._state_event(task, TaskState.RUNNING), lease_plan.event,
            self._event(task.task_id, "workspace.worker_claimed", {
                "task_id": task.task_id, "execution_id": scope.execution_id,
                "effect_id": action.effect_id, "owner_id": lease.owner_id,
                "epoch": lease.epoch, "workspace_digest": self.client.workspace.digest,
                "fence": fence.to_dict(), "fence_digest": fence.digest,
            }),
        ])
        # Ownership, exact decision and execution claim share one commit. A
        # persisted descriptor is only a restriction; activate its gate later.
        self.tasks.store.append_batch(
            claim, expected_heads={**expected_heads, **lease_plan.expected_heads},
        )
        gateway = self._gateway(action, guard=lambda: self._ownership_guard(lease))
        try:
            self.leases.require_active(lease)
            self.fences.issue(fence, self.client.workspace)
            self.leases.require_active(lease)
            permit = gateway.issue_permit(action, approval)

            def heartbeat():
                # This unlocked read only cancels early. The child repeats the
                # authoritative gate check under the workspace lock at rename.
                # A tick is synchronous liveness evidence, not a watchdog.
                self.fences.assert_live(
                    fence, self.client.workspace, arguments_digest=fence.arguments_digest,
                )
                current, _ = self.leases.require_active(lease)
                if self._clock() >= current.heartbeat_at + timedelta(
                    seconds=self.lease_ttl_seconds / 3,
                ):
                    self.leases.renew(lease, ttl_seconds=self.lease_ttl_seconds)
                self.leases.require_active(lease)

            def invoke(arguments):
                self._require_capability(task.user_id, action=action)
                heartbeat()
                # Child sees a revocable scope descriptor, never approval,
                # permit, parent ledger path or ownership mutation methods.
                return self.client.invoke(arguments, fence=fence, heartbeat=heartbeat)

            result = gateway.dispatch(action, permit, invoke,
                                      classify_result=classify_workspace_result)
            final_task = self._finish_owned(proposal, lease, fence, result)
            return WorkspaceTaskResult(final_task, action.effect_id, result["status"],
                                       freeze_json(result))
        except BaseException as exc:
            uncertain = isinstance(exc, DispatchOutcomeUnknown)
            try:
                state = gateway.effects.get(action.stream_id, action.effect_id)
                uncertain = uncertain or state is None or state.status in {
                    EffectStatus.DISPATCH_STARTED, EffectStatus.UNKNOWN,
                    EffectStatus.SUCCEEDED, EffectStatus.RECONCILED_SUCCEEDED,
                }
            except Exception:
                uncertain = True
            try:
                uncertain = self._fail_owned(proposal, lease, fence, uncertain=uncertain)
            except Exception:
                # A fenced/stale owner cannot publish a late terminal event.
                # Existing effect, lease and task facts remain for recovery.
                uncertain = True
            if not isinstance(exc, Exception):
                raise
            if uncertain:
                raise TaskExecutionUnknown(
                    "workspace outcome is unconfirmed; fence and reconcile before a new attempt"
                ) from None
            raise TaskExecutionError("workspace dispatch did not complete") from None

    def _ownership_guard(self, lease):
        _, head = self.leases.require_active(lease)
        return {lease.stream_id: head}

    def _owned_task(self, proposal, lease, fence):
        events = self.tasks.store.verify_stream(self.tasks.stream_id(proposal.task_id))
        task = self.tasks._project_task(events)
        if task is None or task.state is not TaskState.RUNNING:
            raise TaskExecutionError("worker no longer owns a running task")
        claimed = [event for event in events if event.event_type == "workspace.worker_claimed"]
        expected = {
            "task_id": proposal.task_id, "execution_id": proposal.action.scope.execution_id,
            "effect_id": proposal.action.effect_id, "owner_id": lease.owner_id,
            "epoch": lease.epoch, "workspace_digest": self.client.workspace.digest,
            "fence": fence.to_dict(), "fence_digest": fence.digest,
        }
        if len(claimed) != 1 or canonical_json(claimed[0].payload) != canonical_json(expected):
            raise TaskExecutionError("worker ownership evidence differs from the claim")
        if any(event.event_type in {"execution.completed", "execution.failed", "execution.unknown"}
               for event in events):
            raise TaskExecutionError("worker already has a terminal execution event")
        return task, events

    def _fenced_event(self, proposal, lease, fence, fence_digest, events):
        payload = {
            "task_id": proposal.task_id, "execution_id": proposal.action.scope.execution_id,
            "effect_id": proposal.action.effect_id, "action_digest": proposal.action.action_digest,
            "workspace_digest": self.client.workspace.digest, "owner_id": lease.owner_id,
            "epoch": lease.epoch, "token_digest": fence.digest, "fence_digest": fence_digest,
        }
        existing = [event for event in events if event.event_type == "workspace.execution_fenced"]
        if existing:
            if len(existing) != 1 or dict(existing[0].payload) != payload:
                raise TaskExecutionError("worker fencing evidence conflicts with the task")
            return []
        return [self._event(proposal.task_id, "workspace.execution_fenced", payload)]

    def _finish_owned(self, proposal, lease, fence, result):
        self.leases.require_active(lease)
        # Close the old gate before allowing a new effect to own this workspace.
        fence_digest = self.fences.revoke(fence, self.client.workspace)
        release = self.leases.plan_release(lease, fence_evidence_digest=fence_digest)
        task, events = self._owned_task(proposal, lease, fence)
        action = proposal.action
        effect_events = self.tasks.store.verify_stream(action.stream_id)
        effect = _snapshot_from_events(effect_events, action.stream_id, action.effect_id)
        target_effect = EffectStatus.SUCCEEDED if result["status"] == "applied" else EffectStatus.FAILED
        if (
            effect is None or effect.status is not target_effect
            or effect.result_digest != "sha256:" + content_digest(result)
        ):
            raise TaskExecutionError("worker result lacks the matching durable settlement")
        terminal = self._fenced_event(proposal, lease, fence, fence_digest, events)
        target_task = TaskState.COMPLETED if result["status"] == "applied" else TaskState.FAILED
        terminal.append(self._event(task.task_id,
            "execution.completed" if target_task is TaskState.COMPLETED else "execution.failed", {
                "task_id": task.task_id, "execution_id": action.scope.execution_id,
                "worker_session_id": self.client.session_id, "effect_id": action.effect_id,
                "result_digest": content_digest(result), "harness_digest": action.scope.harness_digest,
                **({"error_type": "workspace_edit_rejected"} if target_task is TaskState.FAILED else {}),
            },
        ))
        terminal.extend([self._state_event(task, target_task), release.event])
        self.tasks.store.append_batch(terminal, expected_heads={
            self.tasks.stream_id(task.task_id): events[-1].event_hash,
            action.stream_id: effect_events[-1].event_hash, **release.expected_heads,
        })
        final_task = self.tasks.get_task(task.task_id)
        assert final_task is not None
        return final_task

    def _fail_owned(self, proposal, lease, fence, *, uncertain):
        fence_digest = None
        try:
            fence_digest = self.fences.revoke(fence, self.client.workspace)
        except Exception:
            uncertain = True
        task, events = self._owned_task(proposal, lease, fence)
        effect_events = self.tasks.store.verify_stream(proposal.action.stream_id)
        effect = _snapshot_from_events(effect_events, proposal.action.stream_id, proposal.action.effect_id)
        uncertain = uncertain or effect is None or effect.status in {
            EffectStatus.DISPATCH_STARTED, EffectStatus.UNKNOWN, EffectStatus.SUCCEEDED,
            EffectStatus.RECONCILED_SUCCEEDED,
        }
        resolution = (
            self.leases.plan_mark_unknown(lease, reason_code="workspace_owner_unconfirmed")
            if uncertain else self.leases.plan_release(
                lease, fence_evidence_digest=fence_digest,
                reason_code="workspace_dispatch_not_started",
            )
        )
        pending = []
        if fence_digest is not None:
            pending.extend(self._fenced_event(proposal, lease, fence, fence_digest, events))
        pending.append(self._event(task.task_id,
            "execution.unknown" if uncertain else "execution.failed", {
                "task_id": task.task_id, "execution_id": proposal.action.scope.execution_id,
                "effect_id": proposal.action.effect_id,
                "reason_code": "workspace_owner_unconfirmed",
            },
        ))
        pending.extend([self._state_event(task, TaskState.FAILED), resolution.event])
        self.tasks.store.append_batch(pending, expected_heads={
            self.tasks.stream_id(task.task_id): events[-1].event_hash,
            proposal.action.stream_id: effect_events[-1].event_hash if effect_events else GENESIS_HASH,
            **resolution.expected_heads,
        })
        return uncertain
