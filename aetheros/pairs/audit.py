"""Offline consistency checks. Never contact a provider or execute a candidate here."""

import re
from uuid import UUID

from aetheros.ledger.models import LedgerEvent, canonical_json, verify_event
from aetheros.ledger.store import GENESIS_HASH
from .generate import STREAM
from .grade import SUITES, require, validate_grade
from .protocol import BUDGET, digest, parse, slots


def _unique(value, used):
    require(isinstance(value, str) and str(UUID(value)) == value and value not in used)
    used.add(value)


def _integer(value):
    return type(value) is int and value >= 0


def _validate_reply(task, result):
    """Validate usage and the exact unedited response before releasing a source."""
    status = result["status"]
    if status == "interrupted":
        require(set(result) == {"slot", "status"})
        return None
    require(status in {"timeout", "runtime_error", "invalid_candidate", "frozen"})
    metrics = result["metrics"]
    calls, usage = metrics["provider_attempts"], metrics["usage"]
    require(_integer(calls) and calls <= 1 and metrics["live_attempts"] == 0
            and all(metrics[key] is None for key in ("billed_cost", "estimated_micro_usd", "price_basis"))
            and _integer(result["context_ns"]) and _integer(result["elapsed_ns"])
            and result["context_ns"] <= result["elapsed_ns"])
    if calls:
        require(_integer(metrics["provider_ms"]))
    if usage is not None:
        require(calls and metrics["usage_source"] == "ollama"
                and set(usage) == {"prompt_tokens", "completion_tokens", "total_tokens"}
                and all(_integer(n) and n for n in usage.values())
                and usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"])
    if status in ("timeout", "runtime_error"):
        require(result["candidate_sha256"] is None)
        return None
    runtime, local = result["runtime"], metrics["local_inference"]
    require(usage and usage["completion_tokens"] <= BUDGET.output_tokens
            and usage["prompt_tokens"] <= BUDGET.input_tokens
            and runtime["requests"] == 1 and runtime["cleanup_confirmed"] is True
            and runtime["termination_confirmed"] is True
            and re.fullmatch("[a-f0-9]{64}", runtime["session_sha256"])
            and local["response_sha256"] == digest(result["response"].encode()))
    try:
        source = parse(task, result["response"])
    except (TypeError, SyntaxError, ValueError, RecursionError):
        require(status == "invalid_candidate" and result["candidate_sha256"] is None)
        return None
    require(status == "frozen" and result["candidate_sha256"] == digest(source.encode()))
    return source


def validate_batch(plan, events, commit):
    """Rebuild the verified prefix in order. No partial batch reaches Docker."""
    require(len(events) == 33 and len(plan["slots"]) == 16)
    previous = GENESIS_HASH
    ids, sessions = set(), set()
    for number, raw in enumerate(events, 1):
        event = LedgerEvent(**raw)
        _unique(event.event_id, ids)
        verify_event(event, previous, number)
        require(event.stream_id == STREAM and event.actor_id == "paired-host")
        previous = event.event_hash
    require(events[0]["event_type"] == "registered" and events[0]["payload"] == {
        "plan_sha256": digest(plan), "commit": commit, "slots": 16})
    rows = []
    for n, ((case, arm), slot) in enumerate(zip(slots(), plan["slots"], strict=True), 1):
        start, end = events[2*n-1:2*n+1]
        request, result = start["payload"], end["payload"]
        _unique(request["execution_id"], ids)
        require(start["event_type"] == "reserved" and end["event_type"] == "settled"
                and request["slot"] == slot["slot"] == result["slot"] == n
                and slot["task"] == case.task.slug and slot["arm"] == arm
                and request["request_sha256"] == slot["request_sha256"])
        source = _validate_reply(case.task, result)
        session = result.get("runtime", {}).get("session_sha256")
        if session:
            require(session not in sessions)
            sessions.add(session)
        rows.append((case.task, arm, result, source))
    return rows


def verify_scores(batch, grades):
    seen = set()
    require(len(grades) == 16)
    for (task, _, result, source), row in zip(batch, grades, strict=True):
        if source is None:
            require(row == {"slot": result["slot"], "grades": {}})
            continue
        require(set(row) == {"slot", "grades", "candidate_sha256"}
                and row["slot"] == result["slot"]
                and row["candidate_sha256"] == result["candidate_sha256"])
        require(set(row["grades"]) == set(SUITES))
        for suite, grade in row["grades"].items():
            _unique(grade["run_id"], seen)
            validate_grade(task, source, suite, grade)
            require(grade["duration_ms"] is None or _integer(grade["duration_ms"]))


def outcomes(grades):
    """Ignore ephemeral container IDs and timings only when regrading."""
    return canonical_json([
        {name: {k: v for k, v in grade.items() if k not in {"run_id", "duration_ms"}}
         for name, grade in row["grades"].items()}
        for row in grades
    ])
