"""Eight fixed-denominator pairs. Missing observations never become zero-cost successes."""

from statistics import median
from .grade import require


def _ms(ns):
    return None if ns is None else round(ns / 1_000_000, 3)


def _distribution(values):
    measured = [v for v in values if v is not None]
    return {"count": len(measured), "median": median(measured) if measured else None,
            "max": max(measured, default=None)}


def _total(values):
    return None if None in values else sum(values)


def _row(slot, result, grades):
    metrics = result.get("metrics", {})
    local = metrics.get("local_inference") or {}
    timing = local.get("timings_ns", {})
    retrieval = slot["retrieval"]
    dev = grades.get("development", {})
    independent = grades.get("independent", {})
    valid = all(g.get("status") in ("passed", "failed") for g in (dev, independent))
    passed = valid and independent["status"] == "passed"
    if not grades:
        outcome = result["status"]
    elif not valid:
        outcome = "invalid_observation"
    elif passed:
        outcome = "passed"
    elif retrieval and not retrieval["full_coverage"]:
        outcome = "missing_evidence"
    else:
        outcome = "behavior_mismatch"
    return {
        "slot": slot["slot"], "task": slot["task"], "arm": slot["arm"],
        "category": slot["category"], "valid": valid, "passed": passed, "outcome": outcome,
        "dev_matched": dev.get("matched"), "dev_total": dev.get("total"),
        "matched": independent.get("matched"), "total": independent.get("total"),
        "dev_miss": valid and dev["status"] == "passed" and not passed,
        "context_bytes": slot["context_bytes"], "request_bytes": slot["request_bytes"],
        "citations": retrieval["returned"] if retrieval else 0,
        "truncated": retrieval["truncated"] if retrieval else 0,
        "coverage": retrieval["full_coverage"] if retrieval else None,
        "calls": metrics.get("provider_attempts"), "usage": metrics.get("usage"),
        "ms": {
            "context": _ms(result.get("context_ns")),
            "retrieval_context": _ms(result.get("context_ns")) if retrieval else None,
            "turn": _ms(result.get("elapsed_ns")), "provider": metrics.get("provider_ms"),
            "cold_load": _ms(timing.get("load_duration")),
            "prefill": _ms(timing.get("prompt_eval_duration")),
            "decode": _ms(timing.get("eval_duration")),
            "development": dev.get("duration_ms"), "independent": independent.get("duration_ms"),
        },
    }


def _arm(rows):
    successes = sum(r["passed"] for r in rows)
    usage = {key: _total([(r["usage"] or {}).get(key) for r in rows])
             for key in ("prompt_tokens", "completion_tokens", "total_tokens")}
    tokens = usage["total_tokens"]
    return {
        "denominator": len(rows), "passed": successes,
        "invalid_slots": [r["slot"] for r in rows if not r["valid"]],
        "dev_misses": sum(r["dev_miss"] for r in rows),
        "calls": _total([r["calls"] for r in rows]),
        "metered_slots": sum(bool(r["usage"]) for r in rows),
        "usage": usage, "tokens_per_success": tokens / successes if tokens is not None and successes else None,
        "latency_ms": {k: _distribution([r["ms"][k] for r in rows]) for k in rows[0]["ms"]},
    }


def summarize(plan, batch, scores):
    rows = [_row(slot, item[2], score["grades"])
            for slot, item, score in zip(plan["slots"], batch, scores, strict=True)]
    arms = {k: _arm([r for r in rows if r["arm"] == k]) for k in ("A", "B")}
    require(len(rows) == 16 and all(a["denominator"] == 8 for a in arms.values()))
    pairs = []
    grid = dict(both=0, only_A=0, only_B=0, neither=0)
    complete = grid.copy()
    for i in range(0, 16, 2):
        a, b = sorted(rows[i:i+2], key=lambda r: r["arm"])
        require(a["task"] == b["task"] and a["arm"] == "A" and b["arm"] == "B")
        cell = ("both" if b["passed"] else "only_A") if a["passed"] else (
            "only_B" if b["passed"] else "neither")
        valid = a["valid"] and b["valid"]
        grid[cell] += 1
        if valid:
            complete[cell] += 1
        pairs.append({"task": a["task"], "A": a["slot"], "B": b["slot"], "valid": valid, "cell": cell})
    delta = arms["B"]["passed"] - arms["A"]["passed"]
    # All releases have already passed the input, runtime and source guards.
    limits_ok = all(r["ms"]["turn"] is not None and
                    r["ms"]["turn"] <= 1000 * plan["budget"]["wall_seconds"] for r in rows)
    decision = ("investigate" if sum(complete.values()) < 8 or not limits_ok
                else "trial_candidate" if delta > 0 else "keep_on_demand")
    return {"version": 1, "arms": arms, "pairs": pairs, "slots": rows, "fixed_grid": grid,
            "valid_grid": complete, "valid_pairs": sum(complete.values()), "gain": delta,
            "percentage_points": 100 * delta / 8, "within_wall_budget": limits_ok,
            "decision": decision, "automatic_evidence": True, "model_tool_calls": 0,
            "manual_edits": 0, "paid_calls": 0}
