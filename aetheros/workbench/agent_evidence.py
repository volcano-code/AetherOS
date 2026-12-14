"""Resolve citations only against the bound public revision and dispatch receipts."""

from hashlib import sha256

from aetheros.approvals import ApprovalError
from aetheros.effects.coordinator import _snapshot_from_events
from aetheros.effects.gateway import content_digest
from aetheros.evaluation.agent_cases import PUBLIC, DEMOS, RULE, sources
from aetheros.tasks import agent_turn
from aetheros.tasks.proposal_run import proposal_stream_id
from aetheros.testing.snapshot import SnapshotError, SnapshotFile, _revision


def require(valid):
    if not valid:
        raise ValueError("unbound agent evidence")


def verify_read(store, step, task, owner, result, guards):
    stream = "effect:" + step["effect_id"]
    events = store.verify_stream(stream)
    effect = _snapshot_from_events(events, stream, step["effect_id"])
    scope = events[0].payload["context"]
    require(effect.status.value == "succeeded" and effect.action_digest == step["effect"]
            and scope["task_id"] == task and scope["approver_id"] == owner
            and step["result_digest"] == content_digest(result)
            and effect.result_digest == "sha256:" + step["result_digest"])
    guards[stream] = events[-1].event_hash


def resolve(store, job):
    owner = job["owner_id"]
    stream = "repair:" + content_digest([owner, job["id"]])
    opened = [e.payload for e in store.verify_stream(stream) if e.event_type == "repair.opened"]
    case = PUBLIC[job["case_id"]]
    _, index = agent_turn.snapshot(case)
    rows, guards = [], {}
    require(len(job["rounds"]) <= len(opened) <= job["round"])
    for n, data in enumerate(opened, 1):
        task = data["task_id"]
        require(data["owner_digest"] == content_digest(owner) and data["parent"] == stream
                and data["issue_number"] == job["issue_number"] and data["round"] == n
                and data["case_id"] == case.slug and data["route"] == agent_turn.ROUTE
                and data["harness_digest"] == agent_turn.HARNESS.digest
                and job["base_commit"] in (None, data["base_commit"]))
        name = proposal_stream_id(task)
        events = store.verify_stream(name)
        if len(events) < 2 and n > len(job["rounds"]):
            continue
        require(len(events) == 2 and events[0].event_type == "model.proposal_reserved"
                and events[1].event_type == "model.proposal_settled")
        report = events[1].payload
        require(all(report[k] == v for k, v in events[0].payload.items())
                and all(report[k] == data[k] for k in ("context_digest", "route", "harness_digest"))
                and report["agent_profile"] == agent_turn.profile()
                and report["agent_revision"] == index.revision)
        guards[name] = events[-1].event_hash
        steps, citations, hits = [], [], None
        for step in report["agent_steps"]:
            action = step.get("action")
            if "effect_id" in step:
                if action == "search":
                    require(hits is None)
                    hits = index.search(case.issue, "lexical", 3)
                    result = hits
                else:
                    require(action == "read" and hits and 1 <= step["rank"] <= len(hits))
                    hit = hits[step["rank"]-1]
                    require(step["citation"] == {k: v for k, v in hit.items() if k != "text"}
                            and hit not in citations)
                    citations.append(hit)
                    result = [hit]
                verify_read(store, step, task, owner, {"citations": result}, guards)
            steps.append({k: v for k, v in step.items() if k not in ("effect_id", "citation")})
        if report["status"] == "accepted":
            require(steps[-1]["action"] == "propose" and report["candidate_digest"])
            require(case.slug not in DEMOS or any(c["path"] == RULE for c in citations))
        rows.append({"round": n, "steps": steps, "citations": citations,
                     "revision": index.revision, "candidate_digest": report["candidate_digest"]})
    return rows, guards


def evidence(store, job):
    try:
        return resolve(store, job)
    except Exception:
        raise ApprovalError("evidence_changed", 409) from None


def before_edit(store, job, tests, task):
    rows, guards = evidence(store, job)
    expected = sources(PUBLIC[job["case_id"]])
    files = tuple(SnapshotFile(p, len(v.encode()), sha256(v.encode()).hexdigest())
                  for p, v in sorted(expected.items()))
    try:
        actual = tests.snapshots.revision_for(tests.workspace)
    except SnapshotError:
        raise ApprovalError("evidence_changed", 409) from None
    history = store.verify_stream("repair:" + content_digest([job["owner_id"], job["id"]]))
    if (not rows or len(rows) != job["round"] or not rows[-1]["candidate_digest"]
            or history[-1].event_type != "repair.opened" or history[-1].payload["task_id"] != task
            or proposal_stream_id(task) not in guards or actual != _revision(files)):
        raise ApprovalError("evidence_changed", 409)
    return guards
