"""Persist and restore pending workspace reviews and exact owner decisions."""
from dataclasses import dataclass
from aetheros.security.approval import ApprovalRequest, ApprovalStatus

@dataclass(frozen=True, slots=True)
class RestoredWorkspaceReview:
    proposal: object
    approval: ApprovalRequest
    decision_recorded: bool
    artifact_digest: str

class WorkspaceReviewRecovery:
    """Recovery adapter for WAITING_APPROVAL only; in-flight effects are never replayed."""
    def __init__(self, service, artifact_store):
        self.service, self.artifacts = service, artifact_store

    def persist(self, proposal):
        digest = self.artifacts.save(proposal)
        task_id = proposal.task_id
        events = self.service.tasks.store.verify_stream(self.service.tasks.stream_id(task_id))
        saved = [e for e in events if e.event_type == "workspace.review_artifact_saved"]
        if saved:
            p = saved[0].payload
            if p.get("effect_id") != proposal.action.effect_id or p.get("artifact_digest") != digest:
                raise RuntimeError("task already references a different review artifact")
            return digest
        prepared = [e for e in events if e.event_type == "workspace.change_prepared"]
        if len(prepared) != 1 or prepared[0].payload.get("action_digest") != proposal.action.action_digest:
            raise RuntimeError("artifact does not match the durable prepared action")
        self.service.tasks._append(task_id, "workspace.review_artifact_saved", {
            "task_id": task_id, "effect_id": proposal.action.effect_id,
            "action_digest": proposal.action.action_digest, "artifact_digest": digest,
        }, expected_previous_hash=events[-1].event_hash)
        return digest

    def record_decision(self, proposal, approval):
        self.service._validate_proposal(proposal)
        if (approval.user_id != proposal.action.scope.approver_id
            or approval.decided_by != approval.user_id
            or approval.action_digest != proposal.action.action_digest
            or approval.status not in {ApprovalStatus.APPROVED, ApprovalStatus.DENIED}):
            raise ValueError("decision must be final and bound to the exact owner/action")
        events = self.service.tasks.store.verify_stream(self.service.tasks.stream_id(proposal.task_id))
        payload = {"task_id": proposal.task_id, "effect_id": proposal.action.effect_id,
            "request_id": approval.request_id, "action_digest": approval.action_digest,
            "decision": approval.status.value, "decided_by": approval.decided_by}
        decisions = [e for e in events if e.event_type == "workspace.approval_decided"]
        if decisions:
            if dict(decisions[0].payload) != payload: raise RuntimeError("a different decision is already durable")
            return
        self.service.tasks._append(proposal.task_id, "workspace.approval_decided", payload,
            actor_id=approval.decided_by, expected_previous_hash=events[-1].event_hash)

    def restore(self, task_id):
        events = self.service.tasks.store.verify_stream(self.service.tasks.stream_id(task_id))
        task = self.service.tasks._project_task(events)
        if task is None or task.state.value != "waiting_approval":
            raise RuntimeError("only WAITING_APPROVAL tasks can be restored as reviews")
        prepared = [e for e in events if e.event_type == "workspace.change_prepared"]
        saved = [e for e in events if e.event_type == "workspace.review_artifact_saved"]
        if len(prepared) != 1 or len(saved) != 1: raise RuntimeError("task lacks one durable review artifact reference")
        evidence = saved[0].payload
        if (evidence.get("task_id") != task_id
            or evidence.get("effect_id") != prepared[0].payload.get("effect_id")
            or evidence.get("action_digest") != prepared[0].payload.get("action_digest")):
            raise RuntimeError("artifact reference does not match task evidence")
        proposal = self.artifacts.load(str(evidence["effect_id"]))
        digest = self.artifacts.digest(proposal.action.effect_id)
        if digest != evidence.get("artifact_digest"): raise RuntimeError("artifact digest differs from ledger")
        self.service._validate_proposal(proposal)
        request = proposal.approval_request
        decisions = [e for e in events if e.event_type == "workspace.approval_decided"]
        if len(decisions) > 1: raise RuntimeError("task has multiple approval decisions")
        if decisions:
            p = decisions[0].payload
            if (p.get("effect_id") != proposal.action.effect_id or p.get("action_digest") != proposal.action.action_digest
                or p.get("request_id") != request.request_id or p.get("decided_by") != request.user_id
                or p.get("decision") not in {"approved", "denied"}):
                raise RuntimeError("durable decision does not match restored review")
            request = ApprovalRequest(request.request_id, request.user_id, request.action_digest,
                ApprovalStatus(p["decision"]), p["decided_by"])
        return RestoredWorkspaceReview(proposal, request, bool(decisions), digest)
