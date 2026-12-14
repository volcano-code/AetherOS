"""Recompute paired task outcomes and cost from individual offline observations."""

from collections import Counter
from statistics import median

from aetheros.workbench.telemetry import NATIVE, TOKENS, total, usage_of


def distribution(values):
    observed = [v for v in values if v is not None]
    return {"n": len(observed), "median": median(observed) if observed else None,
            "max": max(observed, default=None)}


def rate(numerator, denominator):
    return numerator / denominator if denominator else None


def verdict(row):
    status = (row.get("independent") or {}).get("status")
    return status if status in {"passed", "failed"} else None


def summarize(trials):
    """All planned slots stay in the denominator, even without a response."""
    rounds = [r for t in trials for r in t["trace"]["rounds"]]
    proposals = [r["proposal"] for r in rounds if r["proposal"]]
    actions = [a for r in rounds for a in r["actions"]]
    calls = [c for p in proposals for c in (p["calls"] or [])]
    complete = all(p["calls"] is not None for p in proposals)
    usage = usage_of(calls) if complete else None
    pairs, repairs, failures = [], [], []
    for trial in trials:
        rows = trial["trace"]["rounds"]
        first, last = (verdict(rows[0]), verdict(rows[-1])) if rows else (None, None)
        pairs.append((first, last))
        if len(rows) == 2 and rows[1]["proposal"]:
            repairs.append((first, last))
        if last != "passed":
            if not rows:
                failures.append("not_started")
            else:
                row = rows[-1]
                score = row.get("independent")
                if score:
                    failures.append("independent_mismatch" if last else score["reason"])
                else:
                    failures.append((row["proposal"] or {}).get("reason")
                                    or trial.get("reason") or "no_candidate")

    extra = [c for r in rounds if r["round"] == 2 and r["proposal"]
             for c in (r["proposal"]["calls"] or [])]
    recovered = repairs.count(("failed", "passed"))
    eligible = sum(a == "failed" for a, b in repairs)
    regressed = repairs.count(("passed", "failed"))
    risk = sum(a == "passed" and b is not None for a, b in repairs)
    passed = sum(b == "passed" for a, b in pairs)
    times = {
        name: distribution(t["trace"][name] for t in trials)
        for name in ("queue_ms", "active_ms", "elapsed_ms")
    }
    times.update({
        "proposal_ms": distribution(p["elapsed_ms"] for p in proposals),
        "provider_ms": distribution(c["provider_ms"] for c in calls),
        "chat_ms": distribution(c["chat_ns"] / 1e6 for c in calls if c["chat_ns"] is not None),
        "mcp_ms": distribution(c["tool"]["mcp_ns"] / 1e6 for c in calls if c["tool"]),
        "review_ms": distribution(a["review_ms"] for a in actions),
        "development_container_ms": distribution(r["development"]["duration_ms"]
                                                 for r in rounds if r.get("development")),
        "independent_container_ms": distribution(r["independent"].get("duration_ms")
                                                 for r in rounds if r.get("independent")),
    })
    for field in NATIVE:
        times[field + "_ms"] = distribution(c["timings_ns"][field] / 1e6
                                           for c in calls if c["timings_ns"][field] is not None)
    for kind in ("edit", "test", "delivery"):
        times[kind + "_ms"] = distribution(a["execution_ms"] for a in actions if a["kind"] == kind)

    extra_known = all(r["proposal"]["calls"] is not None for r in rounds
                      if r["round"] == 2 and r["proposal"])

    return {
        "planned": len(trials), "started": sum(bool(t["trace"]["rounds"]) for t in trials),
        "first_passed": sum(a == "passed" for a, b in pairs), "final_passed": passed,
        "valid_pairs": sum(None not in pair for pair in pairs),
        "unpaired": sum(None in pair for pair in pairs),
        "repairs": len(repairs), "valid_repair_pairs": sum(None not in pair for pair in repairs),
        "recovered": recovered, "recovery_eligible": eligible, "recovery_rate": rate(recovered, eligible),
        "regressed": regressed, "regression_eligible": risk, "regression_rate": rate(regressed, risk),
        "development_misses": sum((r.get("development") or {}).get("status") == "passed"
                                  and verdict(r) == "failed" for r in rounds),
        "statuses": dict(Counter(t["trace"]["status"] for t in trials)),
        "final_failures": dict(Counter(failures)),
        "independent_runs": sum(bool(r.get("independent")) for r in rounds),
        "candidates": sum(r.get("source_sha256") is not None for r in rounds),
        "reservations": len(proposals),
        "unconfirmed_reservations": sum(p["calls"] is None for p in proposals),
        "confirmed_calls": len(calls),
        "model_calls": len(calls) if complete else None,
        "metered_calls": sum(c["usage"] is not None for c in calls),
        "usage": usage, "billed_cost": None,
        "tokens_per_success": rate(usage["total_tokens"], passed) if usage else None,
        "observed_tokens": {k: sum(c["usage"][k] for c in calls if c["usage"]) for k in TOKENS},
        "repair_calls": len(extra) if extra_known else None,
        "repair_tokens": total(c["usage"]["total_tokens"] if c["usage"] else None
                               for c in extra) if extra_known else None,
        "repair_provider_ms": total(c["provider_ms"] for c in extra) if extra_known else None,
        "provider_ms": total(c["provider_ms"] for c in calls) if complete else None,
        "receipts": sum(t["trace"]["receipts"] for t in trials),
        "dispatches": sum(t["trace"]["dispatches"] for t in trials),
        "timings": times,
    }
