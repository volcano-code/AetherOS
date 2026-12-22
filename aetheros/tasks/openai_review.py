"""Validate a frozen demo proposal and its read receipts before a local decision."""

from hashlib import sha256
from pathlib import Path
import re

from aetheros.evaluation.agent_cases import DEMOS, RULE
from aetheros.ledger import EventAppend, GENESIS_HASH, canonical_json
from aetheros.workbench.agent_evidence import verify_read
from aetheros.workbench.patch import patch_text
from . import agent_turn, openai_agent
from .openai_session import DEFAULT_BUDGET, Session
from .openai_smoke import OpenAICompletion, OpenAIProvider, micro_usd
from .orchestrator import TaskOrchestrator
from .proposal_run import proposal_stream_id
from .proposal_store import CandidateStore


def require(valid):
    if not valid:
        raise ValueError("unverified live proposal")


def review_stream(task_id):
    return "openai-review:" + task_id


def _usage(report, steps):
    totals = dict(prompt_tokens=0, completion_tokens=0, total_tokens=0)
    cost = duration = 0
    for step in steps:
        usage = step["usage"]
        for name in totals:
            require(type(usage[name]) is int and usage[name] > 0)
            totals[name] += usage[name]
        inputs, outputs = usage["prompt_tokens"], usage["completion_tokens"]
        require(inputs + outputs == usage["total_tokens"] and inputs <= DEFAULT_BUDGET.input_tokens
                and outputs <= DEFAULT_BUDGET.output_tokens
                and type(step["provider_ms"]) is int and step["provider_ms"] >= 0)
        amount = micro_usd(inputs, outputs)
        require(amount == step["estimated_micro_usd"])
        cost += amount
        duration += step["provider_ms"]
    require(totals == report["usage"] and duration == report["provider_ms"]
            and cost == report["estimated_micro_usd"] <= DEFAULT_BUDGET.max_estimated_micro_usd)
    return totals, cost, duration


def recover(session: Session, root: Path):
    """Reconstruct evidence from verified streams, never from CLI output or the patch."""
    case = DEMOS[session.case_id]
    ctx, store = session.context(), session.store
    candidate = CandidateStore(root / "candidates").recover(
        store, ctx, user_id=session.owner, harness=session.harness,
    )
    patch = root / "unreviewed.patch"
    delta = patch_text(case.before, candidate.replacement).encode()
    require(not patch.is_symlink() and patch.is_file() and patch.stat().st_size == len(delta)
            and patch.read_bytes() == delta)
    stream = proposal_stream_id(ctx.task_id)
    _, settlement = store.verify_stream(stream)
    report = settlement.payload
    steps = report["agent_steps"]
    runtime = report["runtime"]
    require(report["mode"] == "live" and report["endpoint"] == OpenAIProvider.endpoint
            and report["model"] == OpenAICompletion.model and report["route"] == openai_agent.ROUTE
            and report["usage_source"] == "provider" and report["billed_cost"] is None
            and canonical_json(report["budget"]) == canonical_json(openai_agent.limits(DEFAULT_BUDGET))
            and report["live_attempts"] == report["provider_attempts"] == len(steps)
            and 3 <= len(steps) <= openai_agent.MAX_STEPS and runtime["requests"] == 1
            and runtime["cleanup_confirmed"] is True and runtime["termination_confirmed"] is True)
    totals, cost, duration = _usage(report, steps)
    _, index = agent_turn.snapshot(case)
    require(report["agent_revision"] == index.revision)
    guards = {stream: settlement.event_hash}
    hits = index.search(case.issue, "lexical", 3)
    actions = [s["action"] for s in steps]
    require(actions in (["search", "read", "propose"], ["search", "read", "read", "propose"]))
    verify_read(store, steps[0], ctx.task_id, session.owner, {"citations": hits}, guards)
    read = {}
    for step in steps[1:-1]:
        rank = step["rank"]
        require(type(rank) is int and 1 <= rank <= len(hits) and rank not in read)
        hit = hits[rank - 1]
        require(step["citation"] == {k: v for k, v in hit.items() if k != "text"})
        verify_read(store, step, ctx.task_id, session.owner, {"citations": [hit]}, guards)
        read[rank] = hit["path"]
    require(RULE in read.values() and len(guards) == len(steps))
    summary = {
        "case": case.slug, "model": OpenAICompletion.model, "mode": "live",
        "candidate_digest": report["candidate_digest"], "patch_sha256": sha256(delta).hexdigest(),
        "actions": actions, "ranks": list(read), "policy": RULE,
        "live_attempts": len(steps), "usage": totals, "estimated_micro_usd": cost,
        "provider_ms": duration, "billed_cost": None, "mcp_receipts": len(steps) - 1,
    }
    return candidate, summary, guards


def claim(session, root, digest, *, approve, backend_digest=None):
    """Consume a single decision even if the process exits during verification."""
    ctx, store = session.context(), session.store
    task_stream = TaskOrchestrator.stream_id(ctx.task_id)
    task, = store.verify_stream(task_stream)
    candidate, summary, guards = recover(session, root)
    require(digest == summary["candidate_digest"] and type(approve) is bool
            and not (root / "CANCEL").exists())
    if approve:
        require(type(backend_digest) is str and re.fullmatch("[0-9a-f]{64}", backend_digest))
    else:
        require(backend_digest is None)
    stream = review_stream(ctx.task_id)
    event, = store.append_batch([
        EventAppend(stream, "openai.review_approved" if approve else "openai.review_denied",
                    session.owner, {**summary, "backend_digest": backend_digest}),
    ], expected_heads={**guards, task_stream: task.event_hash, stream: GENESIS_HASH})
    return candidate, event
