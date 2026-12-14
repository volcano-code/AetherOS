"""Read-only, per-workflow correlation of verified offline records.

No artifact, executor, remote collector, or user-controlled export fields.
Aliases are scoped to one workflow. Timings remain potentially identifying.
"""

from datetime import datetime

from aetheros.approvals import ApprovalError
from aetheros.approvals.service import ApprovalInbox
from aetheros.effects.coordinator import _snapshot_from_events
from aetheros.effects.gateway import content_digest
from aetheros.integrations.hermes.local_qwen import LocalQwen, profile, q
from aetheros.tasks import agent_turn
from aetheros.tasks.github_delivery import GitHubDeliveryService
from aetheros.tasks.proposal_run import proposal_stream_id
from aetheros.tasks.test_execution import TestExecutionService
from . import telemetry

_KINDS = {
    "awaiting_edit": ("edit", "workspace"),
    "awaiting_test": ("test", "test"),
    "awaiting_delivery": ("delivery", "github"),
}


def _require(condition):
    if not condition:
        raise ValueError("inconsistent workflow evidence")


def _alias(job, kind, value):
    return content_digest([job["id"], kind, value])[:20] if value else None


def _elapsed(start, end):
    if start is None or end is None:
        return None
    delta = datetime.fromisoformat(end) - datetime.fromisoformat(start)
    # Ledger timestamps use wall time. Never convert a clock reversal into a latency.
    return int(delta.total_seconds() * 1000) if delta.total_seconds() >= 0 else None


def _proposal(store, job, opened, local_model, agent):
    run = store.verify_stream(proposal_stream_id(opened["task_id"]))
    if not run:
        return None, None
    first = run[0].payload
    if local_model:
        _require(first["route"] == opened["route"] == (agent_turn.ROUTE if agent else LocalQwen.route)
                 and first["endpoint"] == LocalQwen.endpoint and first["model"] == q.MODEL
                 and first["inference_profile"] == profile())
    else:
        _require(first["route"] == "offline-fixture-v1" and first["endpoint"] == "fixture")
    _require(len(run) <= 2 and run[0].event_type == "model.proposal_reserved"
             and first["context_digest"] == opened["context_digest"]
             and first["harness_digest"] == opened["harness_digest"])
    report = {}
    if len(run) == 2:
        report = run[1].payload
        _require(run[1].event_type == "model.proposal_settled"
                 and all(report[k] == value for k, value in first.items())
                 and report["status"] in {"accepted", "rejected", "unknown"}
                 and type(report["elapsed_ms"]) is int and 0 <= report["elapsed_ms"] < 2**53)
    execution = _alias(job, "proposal", first["execution_id"])
    return {
        "execution": execution,
        **({"calls": telemetry.spans(report, execution, agent),
            "reason": report.get("reason"), "model": first["model"],
            "candidate_digest": report.get("candidate_digest"),
            "budget": dict(first["budget"])} if local_model else {}),
        "model_session": _alias(job, "model", report.get("runtime", {}).get("session_sha256")),
        "status": report.get("status", "unconfirmed"),
        "elapsed_ms": report.get("elapsed_ms"),
        **({"tool_choices": [s.get("action") for s in report.get("agent_steps", ())]} if agent else {}),
    }, report.get("candidate_digest")


def _action(store, job, opened, candidate, stage, ref, review_id, parent_events):
    kind, domain = _KINDS[stage]
    history = store.verify_stream(ApprovalInbox.stream_id(review_id))
    _require(1 <= len(history) <= 2 and history[0].event_type == "approval.review_registered")
    entry = history[0].payload
    ApprovalInbox._validate_meta(entry)
    _require(entry["owner_id"] == job["owner_id"] and entry["kind"] == domain
             and entry["reference"] == ref and entry["review_id"] == review_id)
    receipt = ApprovalInbox.verify_receipt(store, entry, history)
    # A hash chain alone cannot detect a missing suffix. Compare the queue's
    # consumption and the original decision transaction with the receipt.
    if receipt is None:
        _require(not any(e.get("receipt_id") == review_id for e in job["events"]))
    effect_id = execution_id = ref
    if kind == "edit":
        source = store.verify_stream("task:" + ref)
        _require(ref == opened["task_id"] and candidate)
        bound, = [e.payload for e in source
                  if e.event_type == "workspace.model_candidate_bound"]
        _require(bound["task_id"] == ref and bound["candidate_digest"] == candidate
                 and bound["context_digest"] == opened["context_digest"]
                 and bound["action_digest"] == entry["action_digest"])
        effect_id, execution_id = bound["effect_id"], bound["execution_id"]
        decision_event = "workspace.approval_decided"
    else:
        if kind == "test":
            source = store.verify_stream(TestExecutionService.stream_id(ref))
            marker, decision_event = "repair.testing", "test.decision_recorded"
        else:
            source = store.verify_stream(GitHubDeliveryService.stream_id(ref))
            marker, decision_event = "repair.delivery", "github.decision_recorded"
        _require(any(e.event_type == marker and e.payload["task_id"] == opened["task_id"]
                     and e.payload["run_id"] == ref for e in parent_events))
    _require(source and sum(e.event_type == decision_event for e in source) == int(bool(receipt)))

    stream = "effect:" + effect_id
    events = store.verify_stream(stream)
    _require(events and all(e.payload["effect_id"] == effect_id for e in events))
    effect = _snapshot_from_events(events, stream, effect_id)
    scope = events[0].payload["context"]
    _require(effect and effect.action_digest == entry["action_digest"]
             and scope["task_id"] == opened["task_id"] and scope["approver_id"] == job["owner_id"]
             and scope["harness_digest"] == opened["harness_digest"]
             and scope["execution_id"] == execution_id)
    for event in parent_events:
        if event.event_type == "repair.closed" and event.payload["task_id"] == opened["task_id"]:
            recorded = event.payload["heads"].get(stream)
            if recorded:
                _require(any(e.event_hash == recorded for e in events))
    end = source[-1]
    if end.event_type == "execution.completed":
        _require(effect.status.value == "succeeded" and end.payload["effect_id"] == effect_id)
    if end.event_type in {"test.completed", "github.completed"}:
        _require(effect.result_digest == "sha256:" + content_digest(end.payload))
    dispatch = next((e for e in events if e.event_type == "effect.dispatch_started"), None)
    settled = next((e for e in events if e.event_type == "effect.settled"), None)
    if effect.permit_id is not None:
        _require(receipt and receipt["decision"] == "approved"
                 and effect.approved_by == job["owner_id"])
    return {
        "kind": kind,
        "execution": _alias(job, "execution", scope["execution_id"]),
        "worker_session": _alias(job, "worker", scope["hermes_session_id"]),
        "effect": _alias(job, "effect", effect_id),
        "receipt": _alias(job, "receipt", receipt["decision_id"]) if receipt else None,
        "decision": receipt["decision"] if receipt else None,
        "review_ms": _elapsed(history[0].occurred_at, history[1].occurred_at) if receipt else None,
        "dispatched": dispatch is not None,
        "effect_status": effect.status.value,
        "execution_ms": _elapsed(dispatch.occurred_at, settled.occurred_at)
                        if dispatch and settled else None,
    }


def project(store, job, *, local_model=False, agent=False):
    """Export only the terminal workflow's own rounds and registered reviews."""
    try:
        if agent:
            from .agent_evidence import evidence
            evidence(store, job)
        owner = job["owner_id"]
        parent = "repair:" + content_digest([owner, job["id"]])
        history = store.verify_stream(parent)
        opened = [e.payload for e in history if e.event_type == "repair.opened"]
        _require(len(opened) <= job["round"] and len(job["reviews"]) <= 5)
        rounds = []
        for number, row in enumerate(opened, 1):
            _require(row["parent"] == parent and row["owner_digest"] == content_digest(owner)
                     and row["round"] == number and row["case_id"] == job["case_id"])
            proposal, candidate = _proposal(store, job, row, local_model, agent)
            actions = []
            for n, stage, ref, review in job["reviews"]:
                if n == number:
                    actions.append(_action(store, job, row, candidate, stage, ref, review, history))
            record = {"round": number, "task": _alias(job, "task", row["task_id"]),
                      "proposal": proposal, "actions": actions}
            if local_model:
                closed = [e.payload for e in history if e.event_type == "repair.closed"
                          and e.payload["task_id"] == row["task_id"]]
                _require(len(closed) <= 1)
                evidence_digest = closed[0].get("evidence_digest") if closed else None
                if evidence_digest:
                    _require(number <= len(job["rounds"])
                             and job["rounds"][number-1]["evidence_digest"] == evidence_digest)
                record["test_evidence_digest"] = evidence_digest
                record["outcome"] = closed[0]["outcome"] if closed else None
            rounds.append(record)
        all_actions = [a for r in rounds for a in r["actions"]]
        _require(len({a["effect"] for a in all_actions}) == len(job["reviews"]))
        if job["status"] == "published":
            _require(all_actions and all_actions[-1]["kind"] == "delivery"
                     and all_actions[-1]["effect_status"] == "succeeded"
                     and all(a["decision"] == "approved" and a["dispatched"] for a in all_actions))
        if job["status"] == "denied":
            _require(all_actions and all_actions[-1]["decision"] == "denied")
        metrics = {}
        if local_model:
            started = next((e["at"] for e in job["events"] if e["status"] == "proposing"), None)
            metrics = {"totals": telemetry.totals(rounds),
                       "queue_ms": _elapsed(job["created_at"], started),
                       "active_ms": _elapsed(started, job["updated_at"])}
            if job["total_tokens"] is not None:
                _require((metrics["totals"]["usage"] or {}).get("total_tokens") == job["total_tokens"])
        return {
            **metrics, "version": 2 if local_model else 1, "mode": "local_agent" if agent else "local_qwen" if local_model else "offline_fixture",
            "status": job["status"],
            "trace": _alias(job, "workflow", job["id"]), "rounds": rounds,
            "elapsed_ms": _elapsed(job["created_at"], job["updated_at"]),
            "receipts": sum(a["receipt"] is not None for a in all_actions),
            "dispatches": sum(a["dispatched"] for a in all_actions),
            "total_tokens": job["total_tokens"], "billed_cost": None,
        }
    except Exception:
        raise ApprovalError("trace_integrity_error", 409) from None
