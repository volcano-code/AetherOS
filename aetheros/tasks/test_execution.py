"""Explicitly approved tests of an immutable, completed workspace edit.

This host workflow uses the existing Effect Kernel. It is not a second Agent
runtime or a model-visible arbitrary command tool. Its independent run stream
does not reinterpret the original edit task's completed state.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from typing import Any
from uuid import uuid4

from aetheros.effects import EffectStatus
from aetheros.effects.coordinator import _snapshot_from_events
from aetheros.effects.gateway import (
    DispatchDenied, DispatchGateway, DispatchScope, Outcome, PreparedDispatch,
    ToolIdentity, content_digest,
)
from aetheros.harness import HarnessSpec
from aetheros.ledger import EventAppend, GENESIS_HASH
from aetheros.ledger.models import canonical_json, freeze_json, utc_timestamp
from aetheros.security.approval import ApprovalRequest, ApprovalStatus
from aetheros.security.decision import DecisionWritePlan
from aetheros.tasks.models import TaskState
from aetheros.tasks.orchestrator import TaskExecutionError, TaskExecutionUnknown, TaskOrchestrator
from aetheros.tasks.workspace_review_store import WorkspaceReviewStore
from aetheros.testing.backend import DockerTestBackend, TestBackendResult
from aetheros.testing.evidence import (
    TestEvidenceStore, canonical_run_id,
)
from aetheros.testing.snapshot import SnapshotStore, WorkspaceSnapshot
from aetheros.workspaces.files import WorkspaceSpec

_ARGUMENTS = {
    "run_id", "source_task_id", "source_task_head", "source_effect_id", "source_effect_head",
    "source_artifact_digest", "workspace_digest", "snapshot_digest", "revision",
    "backend_digest", "command_id",
}
_TEST_SCHEMA = {
    "version": 1, "name": "aetheros_test_python_unittest",
    "arguments": sorted(_ARGUMENTS), "additional_properties": False,
    "command_id": "python-unittest",
}
_TERMINAL = {"test.completed", "test.denied", "test.unknown"}


@dataclass(frozen=True, slots=True)
class TestRunProposal:
    action: PreparedDispatch
    snapshot: WorkspaceSnapshot
    backend: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "backend", freeze_json(self.backend))

    @property
    def run_id(self) -> str:
        return self.action.effect_id

    @property
    def backend_digest(self) -> str:
        return content_digest(self.backend)

    @property
    def approval_request(self) -> ApprovalRequest:
        return ApprovalRequest(
            f"test-approval:{self.run_id}", self.action.scope.approver_id,
            self.action.action_digest,
        )


@dataclass(frozen=True, slots=True)
class TestRunResult:
    run_id: str
    status: str
    evidence_digest: str | None = None
    report: Mapping[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return json.loads(canonical_json({
            "run_id": self.run_id, "status": self.status,
            "evidence_digest": self.evidence_digest, "report": self.report,
        }))


def _proposal_payload(proposal: TestRunProposal) -> dict[str, Any]:
    action = proposal.action
    return {
        "version": 1,
        "action": {
            "effect_id": action.effect_id, "scope": asdict(action.scope),
            "tool": asdict(action.tool), "arguments": action.copy_arguments(),
            "expires_at": utc_timestamp(action.expires_at),
        },
        "snapshot": proposal.snapshot.to_dict(),
        "backend": proposal.backend,
    }


def _decode_proposal(payload: Mapping[str, Any]) -> TestRunProposal:
    try:
        if (
            set(payload) != {"version", "action", "snapshot", "backend"}
            or type(payload["version"]) is not int or payload["version"] != 1
        ):
            raise ValueError
        value = payload["action"]
        if set(value) != {"effect_id", "scope", "tool", "arguments", "expires_at"}:
            raise ValueError
        action = PreparedDispatch(
            value["effect_id"], DispatchScope(**value["scope"]), ToolIdentity(**value["tool"]),
            value["arguments"], datetime.fromisoformat(value["expires_at"]),
        )
        proposal = TestRunProposal(
            action, WorkspaceSnapshot.from_dict(payload["snapshot"]), payload["backend"],
        )
        arguments = action.arguments
        canonical_run_id(proposal.run_id)
        if (
            set(arguments) != _ARGUMENTS
            or action.effect_id != arguments["run_id"]
            or action.scope.execution_id != proposal.run_id
            or action.scope.task_id != arguments["source_task_id"]
            or action.scope.origin != "aetheros.test_execution.docker"
            or action.scope.profile_id != "tests:python-unittest"
            or arguments["command_id"] != "python-unittest"
            or action.tool != ToolIdentity(
                _TEST_SCHEMA["name"], content_digest(_TEST_SCHEMA), proposal.backend_digest,
            )
            or arguments["backend_digest"] != proposal.backend_digest
            or arguments["snapshot_digest"] != proposal.snapshot.digest
            or arguments["revision"] != proposal.snapshot.revision
            or arguments["workspace_digest"] != proposal.snapshot.workspace_digest
            or proposal.snapshot.run_id != proposal.run_id
            or canonical_json(_proposal_payload(proposal)) != canonical_json(payload)
        ):
            raise ValueError
    except (TypeError, ValueError, KeyError, AttributeError):
        raise TaskExecutionError("invalid persisted test proposal") from None
    return proposal


class TestExecutionService:
    """Trusted-host test approval and evidence, one attempt per run ID.

    Test commands execute only against an independent snapshot. A test result
    never certifies a subsequently changed source tree. Receipts are internal
    host inputs, not an authenticated web approval service.
    """

    def __init__(
        self, tasks: TaskOrchestrator, snapshot_store: SnapshotStore,
        evidence_store: TestEvidenceStore, backend: DockerTestBackend, *,
        workspace: WorkspaceSpec, review_store: WorkspaceReviewStore,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.tasks = tasks
        self.snapshots = snapshot_store
        self.evidence = evidence_store
        self.backend = backend
        self.workspace = workspace
        self.reviews = review_store
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        for private in (snapshot_store.root, evidence_store.root, review_store.root):
            if private == workspace.root or private.is_relative_to(workspace.root):
                raise ValueError("test stores must be outside the editable workspace")

    @staticmethod
    def stream_id(run_id: str) -> str:
        return "test-run:" + canonical_run_id(run_id)

    def _event(self, run_id, event_type, payload, *, actor_id=None):
        return EventAppend(
            self.stream_id(run_id), event_type, actor_id or self.tasks.actor_id, payload,
        )

    def _source(self, task_id: str, harness_digest: str):
        events = self.tasks.store.verify_stream(self.tasks.stream_id(task_id))
        task = self.tasks._project_task(events)
        if (
            task is None or task.state is not TaskState.COMPLETED
            or task.harness_digest != harness_digest
        ):
            raise TaskExecutionError("tests require a completed edit with the exact Harness")
        refs = [event for event in events if event.event_type == "workspace.review_artifact_saved"]
        prepared = [event for event in events if event.event_type == "workspace.change_prepared"]
        completed = [event for event in events if event.event_type == "execution.completed"]
        if len(refs) != 1 or len(prepared) != 1 or len(completed) != 1:
            raise TaskExecutionError("source task is not a single completed workspace edit")
        reference = refs[0].payload
        artifact = self.reviews.load_record(
            reference["effect_id"], expected_digest=reference["artifact_digest"],
        )
        source = artifact.proposal.action
        effect_events = self.tasks.store.verify_stream(source.stream_id)
        effect = _snapshot_from_events(effect_events, source.stream_id, source.effect_id)
        if (
            artifact.workspace is None or artifact.workspace != self.workspace
            or source.scope.task_id != task_id or source.scope.harness_digest != harness_digest
            or source.scope.approver_id != task.user_id
            or reference["task_id"] != task_id
            or reference["action_digest"] != source.action_digest
            or prepared[0].payload["effect_id"] != source.effect_id
            or prepared[0].payload["action_digest"] != source.action_digest
            or prepared[0].payload["workspace_digest"] != self.workspace.digest
            or completed[0].payload["effect_id"] != source.effect_id
            or completed[0].payload["execution_id"] != source.scope.execution_id
            or completed[0].payload["harness_digest"] != harness_digest
            or effect is None or effect.status is not EffectStatus.SUCCEEDED
            or effect.action_digest != source.action_digest
            or effect.result_digest != "sha256:" + completed[0].payload["result_digest"]
        ):
            raise TaskExecutionError("source edit identity or durable outcome differs")
        return task, artifact, events[-1].event_hash, effect_events[-1].event_hash

    def _source_heads(self, proposal: TestRunProposal) -> dict[str, str]:
        args = proposal.action.arguments
        task, artifact, task_head, effect_head = self._source(
            args["source_task_id"], proposal.action.scope.harness_digest,
        )
        if (
            artifact.proposal.action.effect_id != args["source_effect_id"]
            or artifact.digest != args["source_artifact_digest"]
            or task_head != args["source_task_head"] or effect_head != args["source_effect_head"]
            or task.user_id != proposal.action.scope.approver_id
            or artifact.proposal.action.scope.hermes_session_id
            != proposal.action.scope.hermes_session_id
        ):
            raise TaskExecutionError("source changed since test preparation")
        return {
            self.tasks.stream_id(task.task_id): task_head,
            artifact.proposal.action.stream_id: effect_head,
        }

    def prepare(
        self, source_task_id: str, *, harness: HarnessSpec, expires_at: datetime,
    ) -> TestRunProposal:
        task, artifact, task_head, effect_head = self._source(source_task_id, harness.digest)
        run_id = str(uuid4())
        snapshot = self.snapshots.capture(self.workspace, run_id=run_id)
        edited = next(
            (item for item in snapshot.files if item.path == artifact.proposal.preview.edit.path),
            None,
        )
        if edited is None or edited.sha256 != artifact.proposal.preview.after_digest:
            raise TaskExecutionError("source no longer contains the reviewed completed edit")
        descriptor = self.backend.descriptor
        if (
            self.backend.digest != content_digest(descriptor)
            or descriptor["command_id"] != "python-unittest"
        ):
            raise TaskExecutionError("test backend policy is not an admitted fixed profile")
        scope = DispatchScope(
            self.tasks.actor_id, task.user_id, source_task_id, run_id,
            artifact.proposal.action.scope.hermes_session_id, "tests:python-unittest",
            harness.digest, "aetheros.test_execution.docker",
        )
        arguments = {
            "run_id": run_id, "source_task_id": source_task_id, "source_task_head": task_head,
            "source_effect_id": artifact.proposal.action.effect_id,
            "source_effect_head": effect_head, "source_artifact_digest": artifact.digest,
            "workspace_digest": self.workspace.digest, "snapshot_digest": snapshot.digest,
            "revision": snapshot.revision, "backend_digest": self.backend.digest,
            "command_id": "python-unittest",
        }
        action = PreparedDispatch(
            run_id, scope,
            ToolIdentity(_TEST_SCHEMA["name"], content_digest(_TEST_SCHEMA), self.backend.digest),
            arguments, expires_at,
        )
        proposal = TestRunProposal(action, snapshot, descriptor)
        _decode_proposal(_proposal_payload(proposal))
        gateway = DispatchGateway(self.tasks.store, scope, clock=self._clock)
        from .repair_policy import bind_test

        parent, heads = bind_test(self.tasks.store, proposal)
        self.tasks.store.append_batch([
            *parent, gateway.intent_event(action),
            self._event(run_id, "test.prepared", _proposal_payload(proposal)),
        ], expected_heads={
            **heads, **self._source_heads(proposal), action.stream_id: GENESIS_HASH,
            self.stream_id(run_id): GENESIS_HASH,
        })
        return proposal

    def _read(self, run_id):
        events = self.tasks.store.verify_stream(self.stream_id(run_id))
        if not events or events[0].event_type != "test.prepared":
            raise TaskExecutionError("test run does not have a persisted proposal")
        proposal = _decode_proposal(events[0].payload)
        if proposal.run_id != run_id:
            raise TaskExecutionError("test run identity mismatch")
        allowed = {"test.prepared", "test.decision_recorded", "test.claimed", *_TERMINAL}
        kinds = [event.event_type for event in events]
        if (
            any(kind not in allowed for kind in kinds)
            or any(kinds.count(kind) > 1 for kind in allowed)
            or sum(kind in _TERMINAL for kind in kinds) > 1
            or any(kind in _TERMINAL for kind in kinds[:-1])
        ):
            raise TaskExecutionError("invalid test event history")
        decision = None
        claimed = False
        for event in events[1:]:
            if event.payload.get("run_id") != run_id:
                raise TaskExecutionError("test history contains a different run identity")
            if event.event_type == "test.decision_recorded":
                if claimed:
                    raise TaskExecutionError("test decision occurred after execution claim")
                data = event.payload
                try:
                    decision = ApprovalRequest(
                        data["request_id"], data["user_id"], data["action_digest"],
                        ApprovalStatus(data["status"]), data["decided_by"],
                    )
                    if self._decision(proposal, decision) != dict(data):
                        raise ValueError
                except (KeyError, TypeError, ValueError):
                    raise TaskExecutionError("invalid test decision history") from None
            elif event.event_type == "test.claimed":
                if decision is None or decision.status is not ApprovalStatus.APPROVED:
                    raise TaskExecutionError("test claim lacks an exact approved decision")
                if dict(event.payload) != {
                    "run_id": run_id, "action_digest": proposal.action.action_digest,
                    "snapshot_digest": proposal.snapshot.digest,
                    "backend_digest": proposal.backend_digest,
                }:
                    raise TaskExecutionError("test claim identity differs from proposal")
                claimed = True
            elif event.event_type == "test.denied":
                if claimed or decision is None or decision.status is not ApprovalStatus.DENIED:
                    raise TaskExecutionError("test denial lacks a denied decision")
            elif not claimed:
                raise TaskExecutionError("test terminal history lacks an execution claim")
        return proposal, events

    def _pending(self, proposal: TestRunProposal):
        stored, events = self._read(proposal.run_id)
        if canonical_json(_proposal_payload(stored)) != canonical_json(_proposal_payload(proposal)):
            raise TaskExecutionError("test request differs from the persisted proposal")
        if any(event.event_type in {*_TERMINAL, "test.claimed"} for event in events):
            raise TaskExecutionError("test attempt is already claimed or terminal; it cannot replay")
        if (
            proposal.action.scope.principal_id != self.tasks.actor_id
            or proposal.backend_digest != self.backend.digest
            or proposal.snapshot.workspace_digest != self.workspace.digest
        ):
            raise DispatchDenied("test host, workspace or backend policy changed")
        self.snapshots.validate(proposal.snapshot)
        heads = self._source_heads(proposal)
        effect_events = self.tasks.store.verify_stream(proposal.action.stream_id)
        effect = _snapshot_from_events(
            effect_events, proposal.action.stream_id, proposal.action.effect_id,
        )
        if (
            effect is None or effect.status is not EffectStatus.INTENT_RECORDED
            or effect.action_digest != proposal.action.action_digest
        ):
            raise TaskExecutionError("test attempt has already received execution authority")
        heads.update({
            self.stream_id(proposal.run_id): events[-1].event_hash,
            proposal.action.stream_id: effect_events[-1].event_hash,
        })
        return events, heads

    def restore(self, run_id: str) -> TestRunProposal:
        proposal, _ = self._read(run_id)
        self._pending(proposal)
        return proposal

    @staticmethod
    def _decision(proposal, approval):
        request = proposal.approval_request
        if (
            not isinstance(approval, ApprovalRequest)
            or approval.request_id != request.request_id
            or approval.user_id != request.user_id or approval.decided_by != request.user_id
            or approval.action_digest != request.action_digest
            or approval.status not in {ApprovalStatus.APPROVED, ApprovalStatus.DENIED}
        ):
            raise DispatchDenied("test decision must bind the exact action and host owner")
        return {
            "run_id": proposal.run_id, "request_id": approval.request_id,
            "user_id": approval.user_id, "action_digest": approval.action_digest,
            "status": approval.status.value, "decided_by": approval.decided_by,
        }

    def _decision_event(self, proposal, approval, events):
        payload = self._decision(proposal, approval)
        existing = [event for event in events if event.event_type == "test.decision_recorded"]
        if existing:
            if dict(existing[0].payload) != payload:
                raise DispatchDenied("the durable test decision cannot be replaced")
            return []
        return [self._event(
            proposal.run_id, "test.decision_recorded", payload, actor_id=approval.decided_by,
        )]

    def decision(self, run_id: str) -> ApprovalRequest | None:
        proposal, events = self._read(run_id)
        existing = [event for event in events if event.event_type == "test.decision_recorded"]
        if not existing:
            return None
        data = existing[0].payload
        try:
            decision = ApprovalRequest(
                data["request_id"], data["user_id"], data["action_digest"],
                ApprovalStatus(data["status"]), data["decided_by"],
            )
            if self._decision(proposal, decision) != dict(data):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise TaskExecutionError("invalid persisted test decision") from None
        return decision

    def plan_decision(self, proposal: TestRunProposal, approval: ApprovalRequest) -> DecisionWritePlan:
        """Return guarded decision events without recording or dispatching them."""
        events, heads = self._pending(proposal)
        pending = self._decision_event(proposal, approval, events)
        return DecisionWritePlan(tuple(pending), heads)

    def record_decision(self, proposal: TestRunProposal, approval: ApprovalRequest) -> None:
        plan = self.plan_decision(proposal, approval)
        if plan.events:
            self.tasks.store.append_batch(plan.events, expected_heads=plan.expected_heads)

    def _guard(self, proposal, claim_head):
        if self.backend.digest != proposal.backend_digest:
            raise DispatchDenied("test backend policy changed after approval")
        heads = self._source_heads(proposal)
        _, events = self._read(proposal.run_id)
        if events[-1].event_hash != claim_head or events[-1].event_type != "test.claimed":
            raise TaskExecutionError("test attempt no longer owns its claim")
        return {**heads, self.stream_id(proposal.run_id): claim_head}

    def _report(self, proposal, result):
        arguments = proposal.action.arguments
        return {
            "version": 1, "run_id": proposal.run_id,
            **{key: arguments[key] for key in (
                "source_task_id", "source_effect_id", "source_artifact_digest",
                "workspace_digest", "snapshot_digest", "revision", "backend_digest",
            )},
            "harness_digest": proposal.action.scope.harness_digest,
            "action_digest": proposal.action.action_digest,
            "backend": proposal.backend, "result": result.to_dict(),
            "completed_at": utc_timestamp(self._clock()),
        }

    @staticmethod
    def _summary(proposal, status, evidence_digest):
        return {
            "run_id": proposal.run_id, "status": status, "evidence_digest": evidence_digest,
            "revision": proposal.snapshot.revision, "snapshot_digest": proposal.snapshot.digest,
            "harness_digest": proposal.action.scope.harness_digest,
            "backend_digest": proposal.backend_digest,
        }

    def execute(self, proposal: TestRunProposal, approval: ApprovalRequest) -> TestRunResult:
        events, heads = self._pending(proposal)
        pending = self._decision_event(proposal, approval, events)
        action = proposal.action
        initial = DispatchGateway(self.tasks.store, action.scope, clock=self._clock)
        if approval.status is ApprovalStatus.DENIED:
            pending.append(self._event(
                proposal.run_id, "test.denied", {"run_id": proposal.run_id},
                actor_id=approval.decided_by,
            ))
            self.tasks.store.append_batch(pending, expected_heads=heads)
            return TestRunResult(proposal.run_id, "denied")
        initial.validate_approval(action, approval)
        pending.append(self._event(proposal.run_id, "test.claimed", {
            "run_id": proposal.run_id, "action_digest": action.action_digest,
            "snapshot_digest": proposal.snapshot.digest, "backend_digest": proposal.backend_digest,
        }))
        claimed = self.tasks.store.append_batch(pending, expected_heads=heads)
        claim_head = claimed[-1].event_hash
        gateway = DispatchGateway(
            self.tasks.store, action.scope, clock=self._clock,
            guard=lambda: self._guard(proposal, claim_head),
        )
        evidence_digest = None
        try:
            permit = gateway.issue_permit(action, approval)

            def invoke(arguments):
                nonlocal evidence_digest
                if canonical_json(arguments) != canonical_json(action.arguments):
                    raise DispatchDenied("test invocation differs from its approved action")
                self.snapshots.validate(proposal.snapshot)
                runner = self.backend
                if runner.digest != proposal.backend_digest:
                    raise DispatchDenied("test backend policy changed before launch")
                result = runner.run(run_id=proposal.run_id, snapshot_root=proposal.snapshot.root)
                if not isinstance(result, TestBackendResult):
                    raise TypeError("test backend must return typed host evidence")
                self.snapshots.validate(proposal.snapshot)
                evidence_digest = self.evidence.save(self._report(proposal, result))
                return self._summary(proposal, result.status, evidence_digest)

            def classify(result):
                if result["status"] == "passed":
                    return Outcome.SUCCEEDED
                if result["status"] in {"failed", "timed_out", "output_limit"}:
                    return Outcome.FAILED
                return Outcome.UNKNOWN

            summary = gateway.dispatch(action, permit, invoke, classify_result=classify)
            effect_events = self.tasks.store.verify_stream(action.stream_id)
            effect = _snapshot_from_events(effect_events, action.stream_id, action.effect_id)
            expected_status = (
                EffectStatus.SUCCEEDED if summary["status"] == "passed" else EffectStatus.FAILED
            )
            if (
                effect is None or effect.status is not expected_status
                or effect.result_digest != "sha256:" + content_digest(summary)
            ):
                raise TaskExecutionUnknown("test result settlement is unconfirmed")
            self.tasks.store.append_batch([
                self._event(proposal.run_id, "test.completed", summary),
            ], expected_heads={
                **self._guard(proposal, claim_head),
                action.stream_id: effect_events[-1].event_hash,
            })
            return self.read_result(proposal.run_id)
        except BaseException as exc:
            try:
                self.tasks.store.append_batch([
                    self._event(proposal.run_id, "test.unknown", {
                        "run_id": proposal.run_id, "reason_code": "test_attempt_unconfirmed",
                        "evidence_digest": evidence_digest,
                    }),
                ], expected_heads={self.stream_id(proposal.run_id): claim_head})
            except Exception:
                pass
            if not isinstance(exc, Exception):
                raise
            raise TaskExecutionUnknown(
                "test attempt is unconfirmed; inspect its container and evidence, never replay it"
            ) from None

    def read_result(self, run_id: str) -> TestRunResult:
        """Read historical evidence without running Docker or trusting current policy."""
        proposal, events = self._read(run_id)
        terminal = events[-1]
        if terminal.event_type == "test.denied":
            return TestRunResult(run_id, "denied")
        if terminal.event_type not in {"test.completed", "test.unknown"}:
            raise TaskExecutionUnknown("test run has no durable terminal evidence")
        evidence_digest = terminal.payload.get("evidence_digest")
        if evidence_digest is None:
            if terminal.event_type != "test.unknown":
                raise TaskExecutionError("completed test has no evidence reference")
            return TestRunResult(run_id, "unknown")
        evidence = self.evidence.load(run_id, expected_digest=evidence_digest)
        report = evidence.report
        arguments = proposal.action.arguments
        if (
            report["action_digest"] != proposal.action.action_digest
            or report["harness_digest"] != proposal.action.scope.harness_digest
            or any(report[key] != arguments[key] for key in (
                "source_task_id", "source_effect_id", "source_artifact_digest",
                "workspace_digest", "snapshot_digest", "revision", "backend_digest",
            ))
        ):
            raise TaskExecutionError("test evidence differs from the prepared run")
        if terminal.event_type == "test.unknown":
            return TestRunResult(run_id, "unknown", evidence.digest, report)
        status = report["result"]["status"]
        summary = self._summary(proposal, status, evidence.digest)
        if canonical_json(terminal.payload) != canonical_json(summary):
            raise TaskExecutionError("test terminal metadata differs from its evidence")
        effect_events = self.tasks.store.verify_stream(proposal.action.stream_id)
        effect = _snapshot_from_events(
            effect_events, proposal.action.stream_id, proposal.action.effect_id,
        )
        if (
            status == "unknown" or effect is None
            or effect.status is not (
                EffectStatus.SUCCEEDED if status == "passed" else EffectStatus.FAILED
            )
            or effect.result_digest != "sha256:" + content_digest(summary)
        ):
            raise TaskExecutionError("test evidence has no matching durable settlement")
        return TestRunResult(run_id, status, evidence.digest, report)
