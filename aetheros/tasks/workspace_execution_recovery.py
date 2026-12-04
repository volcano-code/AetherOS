"""Fence and inspect interrupted workspace executions without replaying them.

The actual filesystem fence is established before recovery facts are committed.
File digests describe a later observation; they never prove which execution wrote
those bytes and never automatically reconcile an UNKNOWN effect.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

from aetheros.effects import EffectSnapshot, EffectStatus
from aetheros.effects.coordinator import _snapshot_from_events
from aetheros.effects.gateway import content_digest
from aetheros.ledger import ConcurrentAppendError, EventAppend, LedgerEvent
from aetheros.tasks.models import Task, TaskState, transition
from aetheros.tasks.orchestrator import TaskExecutionError, TaskNotFoundError, TaskOrchestrator
from aetheros.tasks.workspace_lease import (
    LeaseScope, LeaseStatus, WorkspaceLeaseCoordinator, WorkspaceLeaseError,
)
from aetheros.tasks.workspace_review_store import WorkspaceReviewArtifact, WorkspaceReviewStore
from aetheros.workspaces.fencing import WorkspaceFenceStore, WorkspaceFenceToken
from aetheros.workspaces.files import ScopedWorkspace, WorkspaceRejected, WorkspaceSpec

_TERMINAL = {"execution.completed", "execution.failed", "execution.unknown"}
_OBSERVATIONS = {"before", "after", "both", "conflict", "unavailable"}
_RECONCILED = {
    "succeeded": EffectStatus.RECONCILED_SUCCEEDED,
    "failed": EffectStatus.RECONCILED_FAILED,
    "not_applied": EffectStatus.RECONCILED_NOT_APPLIED,
}


def _identifier(value, label, limit=256):
    if (
        type(value) is not str or not value.strip() or len(value) > limit
        or any(ord(character) < 32 or ord(character) == 127 for character in value)
    ):
        raise ValueError(f"{label} must be a bounded non-empty identifier")


def _one(events, event_type):
    matched = [event for event in events if event.event_type == event_type]
    if len(matched) != 1:
        raise TaskExecutionError(f"execution requires exactly one {event_type} event")
    return matched[0]


@dataclass(frozen=True, slots=True)
class WorkspaceExecutionRecoveryReport:
    task: Task
    effect_id: str
    effect_status: EffectStatus
    observation: str
    current_digest: str | None
    reconciliation_required: bool
    fence_digest: str

    def to_dict(self) -> dict:
        return {
            "task_id": self.task.task_id, "task_state": self.task.state.value,
            "effect_id": self.effect_id, "effect_status": self.effect_status.value,
            "observation": self.observation, "current_digest": self.current_digest,
            "reconciliation_required": self.reconciliation_required,
            "fence_digest": self.fence_digest,
        }


@dataclass(frozen=True, slots=True)
class _Execution:
    task: Task
    events: tuple[LedgerEvent, ...]
    artifact: WorkspaceReviewArtifact
    token: WorkspaceFenceToken
    effect: EffectSnapshot
    effect_events: tuple[LedgerEvent, ...]
    terminal: LedgerEvent | None

    @property
    def action(self):
        return self.artifact.proposal.action

    @property
    def binding(self):
        action = self.action
        return {
            "task_id": self.task.task_id, "execution_id": action.scope.execution_id,
            "effect_id": action.effect_id, "action_digest": action.action_digest,
            "workspace_digest": self.token.workspace_digest, "owner_id": self.token.owner_id,
            "epoch": self.token.epoch, "token_digest": self.token.digest,
        }


class WorkspaceExecutionRecovery:
    """Trusted-host operational recovery; never starts a worker or issues a permit."""

    def __init__(
        self, tasks: TaskOrchestrator, artifacts: WorkspaceReviewStore, *,
        workspace: WorkspaceSpec, fence_store: WorkspaceFenceStore | None = None,
        clock: Callable[[], datetime] | None = None, actor_id: str = "recovery",
    ) -> None:
        if not isinstance(workspace, WorkspaceSpec):
            raise TypeError("recovery requires an independently configured WorkspaceSpec")
        _identifier(actor_id, "actor_id")
        self.tasks, self.artifacts, self.workspace = tasks, artifacts, workspace
        self.fences = fence_store or WorkspaceFenceStore(artifacts.root / "worker-fences")
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self.leases = WorkspaceLeaseCoordinator(tasks.store, clock=self._clock)
        self.actor_id = actor_id

    def _event(self, task_id, event_type, payload, *, actor_id=None):
        return EventAppend(self.tasks.stream_id(task_id), event_type,
                           actor_id or self.actor_id, payload)

    def _load(self, task_id) -> _Execution:
        events = self.tasks.store.verify_stream(self.tasks.stream_id(task_id))
        task = self.tasks._project_task(events)
        if task is None:
            raise TaskNotFoundError(task_id)
        saved = _one(events, "workspace.review_artifact_saved").payload
        if (
            set(saved) != {"task_id", "effect_id", "action_digest", "artifact_digest"}
            or saved.get("task_id") != task_id
            or type(saved.get("effect_id")) is not str
            or type(saved.get("artifact_digest")) is not str
        ):
            raise TaskExecutionError("invalid exact review artifact reference")
        artifact = self.artifacts.load_record(
            saved.get("effect_id"), expected_digest=saved.get("artifact_digest"),
        )
        proposal = artifact.proposal
        action = proposal.action
        scope = action.scope
        if (
            artifact.workspace != self.workspace or proposal.task_id != task_id
            or saved.get("action_digest") != action.action_digest
            or scope.principal_id != self.tasks.actor_id or scope.approver_id != task.user_id
            or scope.harness_digest != task.harness_digest
            or scope.profile_id != "workspace:" + self.workspace.workspace_id
            or scope.origin != "hermes.registry.workspace"
        ):
            raise TaskExecutionError("review identity differs from the host's task/workspace")
        ScopedWorkspace(self.workspace).validate_identity()
        prepared = _one(events, "workspace.change_prepared").payload
        if dict(prepared) != {
            "task_id": task_id, "execution_id": scope.execution_id, "effect_id": action.effect_id,
            "action_digest": action.action_digest, "workspace_digest": self.workspace.digest,
            "worker_session_id": scope.hermes_session_id,
            "preview_digest": content_digest(proposal.preview.unified_diff),
        }:
            raise TaskExecutionError("prepared review does not match its durable artifact")
        started = _one(events, "execution.started").payload
        if dict(started) != {
            "task_id": task_id, "execution_id": scope.execution_id,
            "execution_kind": "workspace_tool", "worker_session_id": scope.hermes_session_id,
            "harness_digest": scope.harness_digest, "workspace_digest": self.workspace.digest,
        }:
            raise TaskExecutionError("execution start does not match the prepared workspace action")
        decision = _one(events, "workspace.approval_decided")
        if decision.actor_id != task.user_id or dict(decision.payload) != {
            "task_id": task_id, "effect_id": action.effect_id,
            "request_id": proposal.approval_request.request_id,
            "action_digest": action.action_digest, "decision": "approved", "decided_by": task.user_id,
        }:
            raise TaskExecutionError("worker claim lacks its exact durable owner approval")
        claimed = _one(events, "workspace.worker_claimed")
        token = WorkspaceFenceToken.from_dict(claimed.payload.get("fence"))
        if claimed.actor_id != self.tasks.actor_id or dict(claimed.payload) != {
            "task_id": task_id, "execution_id": scope.execution_id, "effect_id": action.effect_id,
            "owner_id": token.owner_id, "epoch": token.epoch,
            "workspace_digest": self.workspace.digest, "fence": token.to_dict(),
            "fence_digest": token.digest,
        }:
            raise TaskExecutionError("worker claim does not match its original fencing identity")
        if (
            token.effect_id != action.effect_id or token.action_digest != action.action_digest
            or token.arguments_digest != content_digest(action.arguments)
            or token.workspace_digest != self.workspace.digest
        ):
            raise TaskExecutionError("worker fence is not bound to the exact approved action")
        # Validate the configured store without adopting a path supplied by the artifact.
        self.fences._validate_binding(token, self.workspace)
        effect_events = self.tasks.store.verify_stream(action.stream_id)
        if not effect_events or any(event.payload.get("effect_id") != action.effect_id for event in effect_events):
            raise TaskExecutionError("workspace effect stream is missing or inconsistent")
        effect = _snapshot_from_events(effect_events, action.stream_id, action.effect_id)
        if effect is None or effect.action_digest != action.action_digest:
            raise TaskExecutionError("workspace effect differs from the exact prepared action")
        terminals = [event for event in events if event.event_type in _TERMINAL]
        if len(terminals) > 1 or any(event.payload.get("execution_id") != scope.execution_id for event in terminals):
            raise TaskExecutionError("workspace task has ambiguous terminal execution evidence")
        return _Execution(task, events, artifact, token, effect, effect_events,
                          terminals[0] if terminals else None)

    def _observe(self, execution):
        preview = execution.artifact.proposal.preview
        try:
            observed = ScopedWorkspace(self.workspace).preview(
                preview.edit.path, preview.edit.replacement,
            ).before_digest
        except (WorkspaceRejected, OSError):
            return "unavailable", None
        before, after = observed == preview.before_digest, observed == preview.after_digest
        return ("both" if before and after else "before" if before else "after" if after else "conflict"), observed

    @staticmethod
    def _report(execution, task, effect_status, observation, current_digest, fence_digest):
        return WorkspaceExecutionRecoveryReport(
            task, execution.action.effect_id, effect_status, observation, current_digest,
            effect_status in {EffectStatus.DISPATCH_STARTED, EffectStatus.UNKNOWN}, fence_digest,
        )

    def _fenced_event(self, execution, fence_digest):
        payload = {**execution.binding, "fence_digest": fence_digest}
        previous = [event for event in execution.events if event.event_type == "workspace.execution_fenced"]
        if len(previous) > 1 or (previous and dict(previous[0].payload) != payload):
            raise TaskExecutionError("durable fencing evidence does not match the original worker")
        if previous:
            return None
        return self._event(execution.task.task_id, "workspace.execution_fenced", payload)

    def _recorded_report(self, execution):
        observed = [event for event in execution.events if event.event_type == "workspace.recovery_observed"]
        if not observed:
            return None
        if len(observed) != 1:
            raise TaskExecutionError("task has multiple operational recovery observations")
        fence_digest = self.fences.revocation_digest(execution.token, self.workspace)
        if self._fenced_event(execution, fence_digest) is not None:
            raise TaskExecutionError("recovery observation lacks durable fencing evidence")
        payload = observed[0].payload
        if any(payload.get(key) != value for key, value in execution.binding.items()):
            raise TaskExecutionError("recovery observation belongs to another execution")
        if set(payload) != set(execution.binding) | {"observation", "current_digest", "effect_status"}:
            raise TaskExecutionError("invalid recovery observation fields")
        if payload.get("observation") not in _OBSERVATIONS:
            raise TaskExecutionError("invalid recovery observation kind")
        digest = payload.get("current_digest")
        if digest is not None and (
            type(digest) is not str or len(digest) != 64
            or any(char not in "0123456789abcdef" for char in digest)
        ):
            raise TaskExecutionError("invalid recovery observation digest")
        if (payload["observation"] == "unavailable") != (digest is None):
            raise TaskExecutionError("observation kind and digest disagree")
        if execution.task.state not in {TaskState.FAILED, TaskState.COMPLETED}:
            raise TaskExecutionError("recorded recovery has no matching terminal task state")
        return self._report(execution, execution.task, execution.effect.status,
                            payload["observation"], digest, fence_digest)

    def recover(self, task_id: str) -> WorkspaceExecutionRecoveryReport:
        execution = self._load(task_id)
        previous = self._recorded_report(execution)
        if previous is not None:
            return previous
        if execution.task.state is not TaskState.RUNNING and not (
            execution.task.state is TaskState.FAILED and execution.terminal is not None
            and execution.terminal.event_type == "execution.unknown"
        ):
            raise TaskExecutionError("only running or uncertain failed executions can be recovered")
        lease, lease_head = self.leases.snapshot(self.workspace.digest)
        scope = LeaseScope(task_id, execution.action.scope.execution_id, execution.action.effect_id,
                           execution.action.action_digest, self.workspace.digest)
        if lease is None or (
            lease.scope != scope or lease.owner_id != execution.token.owner_id
            or lease.epoch != execution.token.epoch
        ):
            raise WorkspaceLeaseError("execution no longer owns the current workspace epoch")
        now = self._clock()
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("recovery clock must return timezone-aware datetimes")
        if now < lease.updated_at:
            raise WorkspaceLeaseError("recovery clock moved backwards")
        if lease.status not in {LeaseStatus.ACTIVE, LeaseStatus.UNKNOWN} or (
            lease.status is LeaseStatus.ACTIVE and now < lease.expires_at
        ):
            raise WorkspaceLeaseError("recovery requires an expired or uncertain worker lease")
        # A busy writer lock or failed fsync aborts here without claiming a fence.
        # A later database failure deliberately does not reactivate the old gate.
        fence_digest = self.fences.revoke(execution.token, self.workspace)
        lease_plan = self.leases.plan_revoke(
            lease, actor_id=self.actor_id, fence_evidence_digest=fence_digest,
        )
        if lease_plan.expected_heads[lease.stream_id] != lease_head:
            raise ConcurrentAppendError("worker lease changed while fencing")
        observation, current_digest = self._observe(execution)
        pending = [lease_plan.event]
        fenced = self._fenced_event(execution, fence_digest)
        if fenced is not None:
            pending.append(fenced)
        effect_status = execution.effect.status
        if effect_status is EffectStatus.DISPATCH_STARTED:
            pending.append(EventAppend(
                execution.action.stream_id, "effect.unknown", self.actor_id,
                {"effect_id": execution.action.effect_id, "reason_code": "worker_fenced_without_settlement"},
            ))
            effect_status = EffectStatus.UNKNOWN
        pending.append(self._event(task_id, "workspace.recovery_observed", {
            **execution.binding, "observation": observation, "current_digest": current_digest,
            "effect_status": effect_status.value,
        }))
        terminal = execution.terminal
        if terminal is None:
            if effect_status in {EffectStatus.SUCCEEDED, EffectStatus.RECONCILED_SUCCEEDED}:
                terminal_type, target = "execution.completed", TaskState.COMPLETED
            elif effect_status is EffectStatus.UNKNOWN:
                terminal_type, target = "execution.unknown", TaskState.FAILED
            else:
                terminal_type, target = "execution.failed", TaskState.FAILED
            pending.append(self._event(task_id, terminal_type, {
                "task_id": task_id, "execution_id": execution.action.scope.execution_id,
                "effect_id": execution.action.effect_id, "reason_code": "fenced_execution_recovery",
            }))
        else:
            target = TaskState.COMPLETED if terminal.event_type == "execution.completed" else TaskState.FAILED
            if target is TaskState.COMPLETED and effect_status not in {
                EffectStatus.SUCCEEDED, EffectStatus.RECONCILED_SUCCEEDED,
            }:
                raise TaskExecutionError("completed execution lacks durable successful effect evidence")
        if execution.task.state is TaskState.RUNNING:
            transition(execution.task, target)
            pending.append(self._event(task_id, "task.state_changed", {
                "task_id": task_id, "from_state": TaskState.RUNNING.value,
                "to_state": target.value, "reason_code": "fenced_execution_recovery",
            }))
        ScopedWorkspace(self.workspace).validate_identity()
        appended = self.tasks.store.append_batch(pending, expected_heads={
            self.tasks.stream_id(task_id): execution.events[-1].event_hash,
            execution.action.stream_id: execution.effect_events[-1].event_hash,
            **lease_plan.expected_heads,
        })
        task_events = execution.events + tuple(event for event in appended if event.stream_id == self.tasks.stream_id(task_id))
        task = self.tasks._project_task(task_events)
        return self._report(execution, task, effect_status, observation, current_digest, fence_digest)

    def reconcile(
        self, task_id: str, *, outcome: str, evidence_reference: str, actor_id: str,
    ) -> WorkspaceExecutionRecoveryReport:
        """Reconcile only after recover() has durably closed worker ownership.

        A normal failed execution may already have a physical fence while its
        ownership remains UNKNOWN. Resolving the effect alone would strand that
        lease, so operational recovery is an explicit prerequisite here.
        """
        if outcome not in _RECONCILED:
            raise ValueError("outcome must be succeeded, failed or not_applied")
        _identifier(evidence_reference, "evidence_reference", 512)
        _identifier(actor_id, "actor_id")
        execution = self._load(task_id)
        if execution.task.state is not TaskState.FAILED or execution.terminal is None or execution.terminal.event_type != "execution.unknown":
            raise TaskExecutionError("reconciliation requires the preserved uncertain failed execution")
        observed = self._recorded_report(execution)
        if observed is None:
            raise TaskExecutionError("recover() must complete before effect reconciliation")
        fence_digest = observed.fence_digest
        payload = {
            **execution.binding, "fence_digest": fence_digest, "outcome": outcome,
            "evidence_reference": evidence_reference, "reconciled_by": actor_id,
        }
        recorded = [event for event in execution.events if event.event_type == "workspace.reconciliation_recorded"]
        if len(recorded) > 1:
            raise TaskExecutionError("task has multiple operator reconciliations")
        if recorded:
            if (
                dict(recorded[0].payload) != payload or recorded[0].actor_id != actor_id
                or execution.effect.status is not _RECONCILED[outcome]
            ):
                raise TaskExecutionError("a different reconciliation is already durable")
            return observed
        if execution.effect.status is not EffectStatus.UNKNOWN:
            raise TaskExecutionError("only UNKNOWN effects can be explicitly reconciled")
        _, lease_head = self.leases.snapshot(self.workspace.digest)
        observation, current_digest = observed.observation, observed.current_digest
        self.tasks.store.append_batch((
            EventAppend(execution.action.stream_id, "effect.reconciled", actor_id, {
                "effect_id": execution.action.effect_id, "outcome": outcome,
                "reconciled_by": actor_id, "external_reference": evidence_reference,
            }),
            self._event(task_id, "workspace.reconciliation_recorded", payload, actor_id=actor_id),
        ), expected_heads={
            self.tasks.stream_id(task_id): execution.events[-1].event_hash,
            execution.action.stream_id: execution.effect_events[-1].event_hash,
            self.leases.stream_id(self.workspace.digest): lease_head,
        })
        return self._report(execution, execution.task, _RECONCILED[outcome],
                            observation, current_digest, fence_digest)
