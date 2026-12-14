"""Frozen development selection and single-pair adoption gates for retrieval v2."""

from fractions import Fraction


_CHALLENGERS = "LFDHPE"
_METHODS = "S" + _CHALLENGERS
_LIFT = Fraction(5, 100)


def _require(valid):
    if not valid:
        raise ValueError("invalid paired retrieval decision input")


def _metrics(summary, method):
    """Check the fixed split totals and compare unrounded integer-derived fractions."""
    row = summary[method]
    fields = ("families", "queries", "gold_count", "hits", "kept", "full_queries",
              "full_families", "context_bytes", "empty", "error", "timeout")
    _require(type(row) is dict and row.get("strategy") == method
             and all(type(row.get(k)) is int and row[k] >= 0 for k in fields)
             and (row["families"], row["queries"], row["gold_count"]) == (12, 24, 30))

    hits, kept = row["hits"], row["kept"]
    full, pairs = row["full_queries"], row["full_families"]
    nonempty = 24 - row["empty"] - row["error"] - row["timeout"]
    _require(0 <= nonempty <= kept <= 3 * nonempty and hits <= kept
             and 2 * pairs <= full <= min(nonempty, 12 + pairs)
             and 0 < row["context_bytes"] <= 24 * 1200
             and type(row.get("mean_bytes")) in (int, float)
             and row["mean_bytes"] == row["context_bytes"] / 24)

    # Each of 24 queries contributes either 0, 1/2 or 1. Only the six dual
    # queries can have one partial hit or the extra hit needed for full recall.
    macro = row.get("macro_recall")
    _require(type(macro) in (float, int) and 0 <= macro <= 1)
    ticks = round(48 * macro)
    partial = ticks - 2 * full
    dual_full = hits - full - partial
    _require(macro == ticks / 48 and 0 <= partial <= nonempty - full
             and 0 <= dual_full <= 6 - partial and full - 18 <= dual_full <= full)
    precision = Fraction(hits, kept) if kept else None
    _require("precision" in row and type(row["precision"]) is not bool
             and row["precision"] == (hits / kept if kept else None))
    return Fraction(ticks, 48), precision


def _latency(p95_us):
    _require(p95_us is None or (type(p95_us) in (int, float) and 0 < p95_us < 2**63))


def _gate(summary, metrics, candidate, p95_us):
    base, row = summary["S"], summary[candidate]
    base_recall, base_precision = metrics["S"]
    recall, precision = metrics[candidate]
    defined = precision is not None and base_precision is not None
    checks = {
        "latency_ok": p95_us is not None and p95_us <= 200_000,
        "macro_recall_nondecreasing": recall >= base_recall,
        "full_queries_nondecreasing": row["full_queries"] >= base["full_queries"],
        "full_families_nondecreasing": row["full_families"] >= base["full_families"],
        "precision_defined": defined,
    }
    by_precision = defined and precision - base_precision >= _LIFT
    by_recall = defined and recall - base_recall >= _LIFT and precision >= base_precision
    return {**checks, "precision_gain_5pp": by_precision,
            "recall_gain_5pp_without_precision_loss": by_recall,
            "passed": all(checks.values()) and (by_precision or by_recall)}


def select(summary: dict, timing: dict) -> dict:
    """Rank six challengers against same-batch S, using warm development P95 in µs."""
    _require(type(summary) is dict and type(timing) is dict
             and set(summary) == set(timing) == set(_METHODS))
    metrics = {s: _metrics(summary, s) for s in _METHODS}
    gates, order = {}, {}
    for method in _METHODS:
        recall, precision = metrics[method]
        row = summary[method]
        _require(type(timing[method]) is dict)
        warm = timing[method].get("warm_us")
        count = 5 * (24 - row["timeout"] - row["error"])
        _require(type(warm) is dict and type(warm.get("count")) is int and warm["count"] == count
                 and "p95" in warm and (warm["p95"] is None) == (count == 0))
        p95 = warm["p95"]
        _latency(p95)
        if method == "S":
            continue
        gates[method] = _gate(summary, metrics, method, p95)
        # Stable sort preserves the frozen code order on an exact tie.
        order[method] = (not gates[method]["passed"], -row["full_families"], -row["full_queries"],
                         -recall, -precision if precision is not None else 1,
                         p95 if p95 is not None else float("inf"), row["context_bytes"])
    ranking = sorted(_CHALLENGERS, key=order.get)
    chosen = ranking[0] if gates[ranking[0]]["passed"] else "S"
    return {"candidate": chosen, "ranking": ranking, "gates": gates}


def decide(summary: dict, candidate: str, p95_us: float) -> dict:
    """Apply the same gates to two aggregate reports, retaining development latency."""
    _require(type(candidate) is str and len(candidate) == 1 and candidate in _CHALLENGERS
             and type(summary) is dict and set(summary) == {"S", candidate})
    _latency(p95_us)
    metrics = {s: _metrics(summary, s) for s in summary}
    gate = _gate(summary, metrics, candidate, p95_us)
    return {"recommended": candidate if gate["passed"] else "S", "gate": gate}
