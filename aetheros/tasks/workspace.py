"""Reviewable workspace tool tasks over the existing task/effect ledger.

The proposal is supplied by a trusted host (or a future reviewed Agent output).
This service is not an LLM planner. Hermes remains the only Agent runtime; the
one-shot child here executes a single registry tool, without a model loop.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
import hashlib
from typing import Any
from uuid import uuid4

from aetheros.capabilities import CapabilityRegistry
from aetheros.effects import EffectStatus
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
from aetheros.ledger.models import canonical_json, freeze_json
from aetheros.security.approval import ApprovalRequest, ApprovalStatus
from aetheros.tasks.models import Task, TaskState
from aetheros.tasks.orchestrator import (
    TaskExecutionError,
    TaskExecutionUnknown,
    TaskNotFoundError,
    TaskOrchestrator,
)
from aetheros.workspaces.files import (
    WORKSPACE_SCHEMA,
    WORKSPACE_TOOL_NAME,
    ScopedWorkspace,
    WorkspacePreview,
)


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
    requests. Capability configuration must be frozen while dispatch is active.
    Raw source, proposed replacement and unified diff stay out of the ledger.
    """

    def __init__(
        self,
        tasks: TaskOrchestrator,
        client: WorkspaceWorkerClient,
        capabilities: CapabilityRegistry,
    ) -> None:
        self.tasks = tasks
        self.client = client
        self.capabilities = capabilities

    def _require_capability(self) -> None:
        manifest = self.client.workspace.manifest
        pin = self.capabilities.require_pin(self.client.session_id, manifest.plugin_id)
        if pin.manifest_digest != manifest.digest or pin.version != manifest.version:
            raise DispatchDenied("worker workspace does not match the reviewed capability pin")

    def _tool(self) -> ToolIdentity:
        return ToolIdentity(
            WORKSPACE_TOOL_NAME, content_digest(WORKSPACE_SCHEMA),
            self.client.workspace.manifest.digest,
        )

    def _gateway(self, action: PreparedDispatch) -> DispatchGateway:
        return DispatchGateway(self.tasks.store, action.scope)

    def prepare(
        self,
        task_id: str,
        *,
        harness: HarnessSpec,
        path: str,
        replacement: str,
        expires_at: datetime,
    ) -> WorkspaceTaskProposal:
        events = self.tasks.store.verify_stream(self.tasks.stream_id(task_id))
        task = self.tasks._project_task(events)
        if task is None:
            raise TaskNotFoundError(task_id)
        if task.harness_digest != harness.digest:
            raise TaskExecutionError("workspace proposal must use the task's pinned Harness")
        if task.state not in {TaskState.CREATED, TaskState.PLANNED}:
            raise TaskExecutionError("task already has an execution or proposal")
        self._require_capability()
        preview = ScopedWorkspace(self.client.workspace).preview(path, replacement)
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
        gateway = DispatchGateway(self.tasks.store, scope)
        arguments = {"workspace_digest": self.client.workspace.digest, "edit": preview.edit.to_dict()}
        # Validate bounded immutable data and expiry before claiming the task.
        candidate = PreparedDispatch(str(uuid4()), scope, self._tool(), arguments, expires_at)
        gateway._validate(candidate)
        if task.state is TaskState.CREATED:
            self.tasks._transition(task_id, TaskState.PLANNED,
                                   expected_previous_hash=events[-1].event_hash)
            events = self.tasks.store.verify_stream(self.tasks.stream_id(task_id))
        claim_task = self.tasks._project_task(events)
        if (
            claim_task is None or claim_task.state is not TaskState.PLANNED
            or any(event.event_type in {"execution.started", "workspace.change_prepared"}
                   for event in events)
        ):
            # Another preparer may have reached WAITING_APPROVAL during the
            # CREATED -> PLANNED gap. WAITING_APPROVAL -> RUNNING is a valid
            # general transition, but must never authorize a second proposal.
            raise TaskExecutionError("task was already claimed by another execution")
        self.tasks._transition(task_id, TaskState.RUNNING,
                               expected_previous_hash=events[-1].event_hash)
        recorded = False
        try:
            self.tasks._append(task_id, "execution.started", {
                "task_id": task_id,
                "execution_id": execution_id,
                "execution_kind": "workspace_tool",
                "worker_session_id": self.client.session_id,
                "harness_digest": harness.digest,
                "workspace_digest": self.client.workspace.digest,
            })
            recorded = True
            action = gateway.prepare(
                self._tool(), arguments, expires_at=expires_at, effect_id=candidate.effect_id,
            )
            self.tasks._append(task_id, "workspace.change_prepared", {
                "task_id": task_id,
                "execution_id": execution_id,
                "effect_id": action.effect_id,
                "action_digest": action.action_digest,
                "workspace_digest": self.client.workspace.digest,
                "worker_session_id": self.client.session_id,
                "preview_digest": content_digest(preview.unified_diff),
            })
            self.tasks._transition(task_id, TaskState.WAITING_APPROVAL)
            return WorkspaceTaskProposal(action, preview)
        except Exception:
            if recorded:
                self.tasks._mark_failed(task_id, execution_id, "workspace_preparation_failed")
            raise

    def _validate_proposal(self, proposal: WorkspaceTaskProposal):
        action = proposal.action
        scope = action.scope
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
        if self.tasks._terminal_event_type(task.task_id, scope.execution_id) is not None:
            raise TaskExecutionError("workspace execution already has a terminal outcome")
        self._require_capability()
        return task, events[-1].event_hash

    def execute(
        self, proposal: WorkspaceTaskProposal, approval: ApprovalRequest,
    ) -> WorkspaceTaskResult:
        task, last_hash = self._validate_proposal(proposal)
        action = proposal.action
        scope = action.scope
        if (
            approval.user_id != task.user_id or approval.decided_by != task.user_id
            or approval.action_digest != action.action_digest
            or approval.status not in {ApprovalStatus.APPROVED, ApprovalStatus.DENIED}
        ):
            raise DispatchDenied("a final owner decision must match this exact proposal")
        if approval.status is ApprovalStatus.DENIED:
            cancelled = self.tasks._transition(
                task.task_id, TaskState.CANCELLED, actor_id=task.user_id,
                expected_previous_hash=last_hash, reason_code="workspace_approval_denied",
            )
            self.tasks._append(task.task_id, "execution.failed", {
                "task_id": task.task_id, "execution_id": scope.execution_id,
                "error_type": "workspace_approval_denied", "effect_id": action.effect_id,
            }, actor_id=task.user_id)
            return WorkspaceTaskResult(cancelled, action.effect_id, "denied", freeze_json({
                "status": "denied", "code": "approval_denied",
            }))

        gateway = self._gateway(action)
        gateway.validate_approval(action, approval)
        self.tasks._transition(task.task_id, TaskState.RUNNING, expected_previous_hash=last_hash)
        try:
            permit = gateway.issue_permit(action, approval)

            def invoke(arguments):
                self._require_capability()
                # No proposal/receipt/permit/ledger location is sent to child.
                return self.client.invoke(arguments)

            result = gateway.dispatch(action, permit, invoke,
                                      classify_result=classify_workspace_result)
            if result["status"] == "rejected":
                self.tasks._mark_failed(task.task_id, scope.execution_id, "workspace_edit_rejected")
            else:
                self.tasks._append(task.task_id, "execution.completed", {
                    "task_id": task.task_id, "execution_id": scope.execution_id,
                    "worker_session_id": self.client.session_id,
                    "effect_id": action.effect_id, "result_digest": content_digest(result),
                    "harness_digest": scope.harness_digest,
                })
                self.tasks._transition(task.task_id, TaskState.COMPLETED)
            final_task = self.tasks.get_task(task.task_id)
            assert final_task is not None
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
                if uncertain:
                    self.tasks._mark_unknown(task.task_id, scope.execution_id, None,
                                             "workspace_outcome_unconfirmed")
                else:
                    self.tasks._mark_failed(task.task_id, scope.execution_id,
                                            "workspace_dispatch_not_completed")
            except Exception:
                # Leave existing durable execution/effect facts for explicit
                # recovery after the old worker is stopped. Never retry here.
                uncertain = True
            if not isinstance(exc, Exception):
                raise
            if uncertain:
                raise TaskExecutionUnknown(
                    "workspace outcome is unconfirmed; inspect and reconcile before a new attempt"
                ) from None
            raise TaskExecutionError("workspace dispatch did not complete") from None
