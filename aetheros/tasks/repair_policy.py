"""Cross-stream guards shared by the ordinary one-shot host services.

Each managed edit has an immutable child index. Checking its absence in the
same transaction also preserves the existing, independent task semantics.
"""

from aetheros.effects.gateway import content_digest
from aetheros.ledger import EventAppend, GENESIS_HASH
from aetheros.ledger.models import canonical_json
from .orchestrator import TaskExecutionError


def child_stream(task_id):
    return "repair-child:" + content_digest(task_id)


def _current(store, task_id, stage):
    stream = child_stream(task_id)
    child = store.verify_stream(stream)
    if not child:
        return None, {stream: GENESIS_HASH}
    data = child[0].payload
    if (len(child) != 1 or child[0].event_type != "repair.opened"
            or data.get("task_id") != task_id or not data.get("parent", "").startswith("repair:")):
        raise TaskExecutionError("invalid repair child binding")
    parent = data["parent"]
    history = store.verify_stream(parent)
    if (not history or history[-1].event_type != stage
            or history[-1].payload.get("task_id") != task_id
            or not any(e.event_type == "repair.opened" and e.payload == data for e in history)):
        raise TaskExecutionError("repair stage is closed or belongs to another child")
    guards = {stream: child[0].event_hash, parent: history[-1].event_hash}
    if data.get("round") == 2:
        if (len(history) < 4 or history[2].event_type != "repair.closed"
                or history[2].payload.get("outcome") != "repairable"):
            raise TaskExecutionError("missing repair eligibility evidence")
        guards.update(history[2].payload["heads"])
    return data, guards


def proposal_heads(store, task_id, descriptor, expected_heads, persistent, *, is_repair=False):
    data, heads = _current(store, task_id, "repair.opened")
    if is_repair != bool(data and data.get("round") == 2):
        raise TaskExecutionError("repair feedback requires the second managed round")
    if data and (
        not persistent or (expected_heads or {}).get(data["parent"]) != heads[data["parent"]]
        or any(canonical_json(data[key]) != canonical_json(descriptor.get(key))
               for key in ("context_digest", "image_id", "route", "budget"))
    ):
        raise TaskExecutionError("proposal does not match the reserved repair budget and source")
    return heads


def verify_host(store, context, workflow, candidates=None):
    from .repair import RepairWorkflow

    if (type(workflow) is not RepairWorkflow or workflow.store.database != store.database
            or (candidates is not None and candidates is not workflow.candidates)):
        raise TaskExecutionError("managed repair requires its bound workflow and private store")
    actual, _, guards = workflow._active()
    if actual.digest != context.digest:
        raise TaskExecutionError("workflow context changed")
    workflow.issues.verify_current(workflow.issues.read(context.task_id))
    return guards


def edit_heads(store, task_id, workspace, context, workflow):
    data, heads = _current(store, task_id, "repair.opened")
    if data and (context is None or context.digest != data["context_digest"]
                 or workspace.digest != data["workspace_digest"]):
        raise TaskExecutionError("managed edits require the reserved candidate and workspace")
    if data:
        heads.update(verify_host(store, context, workflow))
    return heads


def bind_test(store, proposal):
    task_id = proposal.action.scope.task_id
    data, heads = _current(store, task_id, "repair.opened")
    if not data:
        return [], heads
    readonly = {f.path: f.sha256 for f in proposal.snapshot.files if f.path != data["path"]}
    if (proposal.snapshot.workspace_digest != data["workspace_digest"]
            or readonly != data["read_only_sha256"]
            or proposal.backend_digest != data["backend_digest"]):
        raise TaskExecutionError("managed tests require the original driver and backend")
    return [EventAppend(data["parent"], "repair.testing", "repair-host", {
        "task_id": task_id, "run_id": proposal.run_id, "snapshot_digest": proposal.snapshot.digest,
    })], heads


def bind_delivery(store, proposal):
    task_id = proposal.action.scope.task_id
    data, heads = _current(store, task_id, "repair.closed")
    if not data:
        return [], heads
    last = store.verify_stream(data["parent"])[-1]
    result = last.payload
    source = proposal.action.arguments["source"]
    if (last.event_hash != heads[data["parent"]] or result["outcome"] != "passed"
            or result["run_id"] != source["test_run_id"]
            or result["evidence_digest"] != source["test_evidence_digest"]
            or content_digest(proposal.plan.base.to_dict()) != data["base_digest"]):
        raise TaskExecutionError("delivery requires the exact final repair, evidence and Git parent")
    return [EventAppend(data["parent"], "repair.delivery", "repair-host", {
        "task_id": task_id, "run_id": proposal.run_id, "test_run_id": result["run_id"],
        "plan_digest": proposal.plan.digest,
    })], heads
