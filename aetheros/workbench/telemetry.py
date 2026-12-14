"""Data-only spans for local model calls. Never export prompts or tool arguments."""

from aetheros.effects.gateway import content_digest

TOKENS = ("prompt_tokens", "completion_tokens", "total_tokens")
NATIVE = ("total_duration", "load_duration", "prompt_eval_duration", "eval_duration")


def check(ok):
    if not ok:
        raise ValueError("inconsistent local telemetry")


def count(n):
    check(type(n) is int and 0 <= n < 2**53)
    return n


def total(values):
    items = list(values)
    return None if None in items else sum(count(v) for v in items)


def usage_of(calls):
    if not calls or any(c["usage"] is None for c in calls):
        return None
    for call in calls:
        usage = call["usage"]
        check(set(usage) == set(TOKENS))
        a, b, ab = (count(usage[k]) for k in TOKENS)
        check(a > 0 and b > 0 and a + b == ab)
    return {key: sum(c["usage"][key] for c in calls) for key in TOKENS}


def spans(report, execution, agent):
    """A reservation without a settlement has unknown cardinality, not zero."""
    if not report:
        return None
    n = count(report["provider_attempts"])
    check(n <= report["budget"]["requests"] and report["live_attempts"] == 0)
    if agent:
        steps = report["agent_steps"]
    else:
        steps = [{**(report.get("local_inference") or {}), "usage": report["usage"],
                  "provider_ms": report["provider_ms"], "request_sha256": report["request_sha256"],
                  "request_bytes": report["request_bytes"]}] if n else []
    check(n == len(steps))
    calls = []
    for i, step in enumerate(steps, 1):
        key = content_digest([execution, i])[:20]
        usage = step.get("usage")
        native = step.get("timings_ns", {})
        action = step.get("action")
        check(action in (None, "search", "read", "propose", "stop"))
        tool = None
        if "effect_id" in step:
            check(action in ("search", "read"))
            tool = {"effect": content_digest([key, step["effect_id"]])[:20],
                    "kind": action, "mcp_ns": count(step["mcp_ns"]), "hits": count(step["count"])}
        calls.append({
            "call": key, "ordinal": i, "action": action, "tool": tool,
            "request_sha256": step["request_sha256"], "request_bytes": count(step["request_bytes"]),
            "response_sha256": step.get("output_digest", report.get("response_sha256") if not agent else None),
            "usage": dict(usage) if usage is not None else None,
            "provider_ms": count(step["provider_ms"]), "chat_ns": step.get("elapsed_ns"),
            "ollama_version": step.get("ollama_version"),
            "timings_ns": {k: count(native[k]) if native.get(k) is not None else None for k in NATIVE},
        })
        if usage is not None:
            usage_of([calls[-1]])
        if calls[-1]["chat_ns"] is not None:
            count(calls[-1]["chat_ns"])
    check(usage_of(calls) == report.get("usage"))
    check(not calls or total(c["provider_ms"] for c in calls) == report["provider_ms"])
    return calls


def totals(rounds):
    proposals = [r["proposal"] for r in rounds if r["proposal"]]
    known = all(p["calls"] is not None for p in proposals)
    calls = [c for p in proposals for c in (p["calls"] or [])]
    tools = [c["tool"] for c in calls if c["tool"]]
    actions = [a for r in rounds for a in r["actions"]]
    for entries, key in ((proposals, "execution"), (calls, "call"), (tools, "effect"), (actions, "effect")):
        check(len({x[key] for x in entries}) == len(entries))
    return {
        "reservations": len(proposals),
        "model_calls": len(calls) if known else None,
        "usage": usage_of(calls) if known else None,
        "metered_calls": sum(c["usage"] is not None for c in calls),
        "provider_ms": total(c["provider_ms"] for c in calls) if known else None,
        "proposal_ms": total(p["elapsed_ms"] for p in proposals),
        "verified_reads": len(tools) if known else None,
        "mcp_ns": total(t["mcp_ns"] for t in tools) if known else None,
        "review_ms": total(a["review_ms"] for a in actions),
        **{kind + "_ms": total(a["execution_ms"] for a in actions
                                if a["kind"] == kind and a["dispatched"])
           for kind in ("edit", "test", "delivery")},
    }
