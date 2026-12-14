"""Synthetic paired summaries for the precommitted retrieval decision."""

import json
import unittest

from aetheros.retrieval.v2.decision import decide, select


def summary(method, *, full=8, pairs=2, partial=0, dual=0, kept=32, size=800,
            timeout=0, error=0, empty=0):
    hits = full + partial + dual
    return {
        "strategy": method, "families": 12, "queries": 24, "gold_count": 30,
        "full_queries": full, "full_families": pairs, "hits": hits, "kept": kept,
        "macro_recall": (2 * full + partial) / 48,
        "precision": hits / kept if kept else None, "mean_bytes": size,
        "context_bytes": size * 24, "timeout": timeout, "error": error, "empty": empty,
    }


def batch():
    summaries = {s: summary(s) for s in "SLFDHPE"}
    timing = {s: {"warm_us": {"count": 120, "p50": 90, "p95": 100}} for s in summaries}
    return summaries, timing


class DecisionTests(unittest.TestCase):
    def test_exact_five_point_precision_gain_and_latency_boundary(self):
        rows = {"S": summary("S"), "D": summary("D", dual=1, kept=30)}
        # 9/30 - 8/32 is exactly 0.05 even though the float difference is smaller.
        self.assertEqual(decide(rows, "D", 200_000)["recommended"], "D")
        self.assertEqual(decide(rows, "D", 200_000.001)["recommended"], "S")
        rows["D"] = summary("D", dual=1, kept=31)
        self.assertEqual(decide(rows, "D", 100)["recommended"], "S")

    def test_recall_lift_requires_no_precision_loss(self):
        rows = {"S": summary("S")}
        for partial, kept, expected in [(2, 40, "S"), (3, 44, "P"), (3, 45, "S")]:
            rows["P"] = summary("P", partial=partial, kept=kept)
            self.assertEqual(decide(rows, "P", 110)["recommended"], expected)

    def test_precision_cannot_offset_lost_recall_queries_or_families(self):
        rows = {"S": summary("S", partial=1, kept=36)}
        for other in (summary("E", kept=24), summary("E", full=7, partial=4, kept=24),
                      summary("E", full=10, pairs=1, kept=24)):
            rows["E"] = other
            self.assertEqual(decide(rows, "E", 100)["recommended"], "S")

    def test_no_candidate_when_none_pass_or_when_precision_is_undefined(self):
        rows, timing = batch()
        self.assertEqual(select(rows, timing)["candidate"], "S")
        rows["L"] = summary("L", full=0, pairs=0, kept=0, timeout=12, error=12)
        timing["L"]["warm_us"] = {"count": 0, "p50": None, "p95": None}
        self.assertFalse(select(rows, timing)["gates"]["L"]["passed"])
        rows["S"] = summary("S", full=0, pairs=0, kept=0, empty=24)
        self.assertEqual(select(rows, timing)["candidate"], "S")

    def test_gate_then_coverage_then_recall_then_precision(self):
        rows, timing = batch()
        rows.update(L=summary("L", full=9, pairs=4, kept=30), F=summary("F", full=10, pairs=3),
                    D=summary("D", full=9, pairs=3, partial=1),
                    H=summary("H", full=9, pairs=3, partial=1, kept=33),
                    P=summary("P", full=9, pairs=3, kept=26),
                    E=summary("E", full=12, pairs=6))
        timing["E"]["warm_us"]["p95"] = 200_001
        chosen = select(rows, timing)
        self.assertEqual(chosen["ranking"], list("LFDHPE"))
        self.assertEqual(chosen["candidate"], "L")
        self.assertEqual(json.loads(json.dumps(chosen, allow_nan=False)), chosen)
        for method in chosen["ranking"]:
            p95 = timing[method]["warm_us"]["p95"]
            pair = {s: rows[s] for s in ("S", method)}
            self.assertEqual(chosen["gates"][method], decide(pair, method, p95)["gate"])

    def test_ties_use_lower_latency_then_bytes_then_fixed_method_order(self):
        rows, timing = batch()
        for method in "EPHDFL":
            rows[method] = summary(method, full=10, pairs=3, size=810 if method == "F" else 800)
        timing["L"]["warm_us"]["p95"] = 101
        self.assertEqual(select(dict(reversed(rows.items())), timing)["ranking"], list("DHPEFL"))

    def test_failed_slots_stay_in_denominators_and_out_of_latency_samples(self):
        rows, timing = batch()
        rows["F"] = summary("F", full=10, pairs=3, timeout=1, error=1, empty=1)
        with self.assertRaises(ValueError):
            select(rows, timing)
        timing["F"]["warm_us"]["count"] = 110
        self.assertEqual(select(rows, timing)["candidate"], "F")

    def test_reject_missing_extra_swapped_or_fabricated_totals(self):
        rows, timing = batch()
        with self.assertRaises(ValueError):
            decide(rows, "L", 100)
        with self.assertRaises(ValueError):
            select(rows, {s: timing[s] for s in "SLFDHP"})
        with self.assertRaises(ValueError):
            select({s: rows[s] for s in "SLFDHP"}, timing)
        pair = {"S": rows["S"], "D": rows["D"]}
        for bad in ({"queries": 23}, {"families": 11}, {"gold_count": 29},
                    {"strategy": "S"}, {"precision": 0.9}, {"full_queries": True},
                    {"macro_recall": 0.9}, {"full_families": 6}, {"empty": 18},
                    {"context_bytes": 999_999}, {"timeout": -1}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                decide({**pair, "D": dict(pair["D"], **bad)}, "D", 100)
        for bad in (False, -10, float("nan"), float("inf"), "100"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                decide(pair, "D", bad)
