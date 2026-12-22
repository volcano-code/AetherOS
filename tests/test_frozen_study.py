"""Pin the published observations, including every exclusion, without running the model."""
from copy import deepcopy
import json
import runpy
import unittest

from aetheros.history import study_v2 as s, receipt_v2
from aetheros.history.holdout import cohort
from aetheros.history.pair_protocol import load_checked
from scripts import aetheros_swap_review as review

ROOT = s.PUBLIC
index = "44945155512ced883c018034e45c344a668af92c41307fb130d995bd28bc83da"


class FrozenStudy(unittest.TestCase):
    def setUp(self):
        self.plan = load_checked(ROOT / "plan.json", review.PLAN)
        self.batch = load_checked(ROOT / "frozen.json", review.BATCH)
        self.report = load_checked(ROOT / "report.json", review.REPORT)

    def test_separate_posthoc_results_and_confirmed_receipts(self):
        self.assertEqual([c.key for c in cohort()], ["N1", "N2", "N3"])
        for path, expected in self.plan["protocol"]["source_sha256"].items():
            self.assertEqual(s.digest((s.ROOT / path).read_bytes()), expected, path)
        actual = s.score(self.plan, self.batch, review.BATCH, self.report["grades"])
        self.assertEqual(actual, self.report)
        summary = runpy.run_path(str(ROOT / "recount.py"))["check"](ROOT, index)
        self.assertEqual(summary, actual["summary"])
        self.assertEqual(summary["valid_pairs"], 0)
        a, b = (summary["arms"][arm] for arm in "AB")
        self.assertEqual((a["known_tokens"], b["known_tokens"]), (4007, 5482))
        self.assertEqual((a["attempts"], b["attempts"], b["confirmed"]), (6, 12, 11))
        self.assertEqual(self.report["grades"], [None]*6)
        swap = load_checked(ROOT / "swap/receipt.json",
                            "3be4f9b954363da2b9d36678bd40fcf00a8537f46be0024988e6f2886865c203")
        self.assertTrue(swap["posthoc"] and swap["matches_upstream_module"])
        self.assertFalse(swap["affects_score"])
        self.assertEqual([x["matched"] for x in swap["after"]], [6, 9])
        self.assertEqual(list(map(s.equivalent, swap["after"])), list(map(s.equivalent, swap["clean"])))

    def test_grading_without_approval_and_changed_collection_refused(self):
        with self.assertRaises(ValueError):
            s.score(self.plan, self.batch, review.BATCH, [None]*5+[{}])
        bad = deepcopy(self.plan["controls"])
        bad["N3"]["parent"][0]["collection_sha256"] = "0"*64
        with self.assertRaises(ValueError):
            s.validate_controls(bad, set())

    def test_completed_local_probe_and_truncated_lower_budget(self):
        probes = [json.loads((ROOT / f"smoke-{n}.json").read_bytes()) for n in (2, 64)]
        rejected = probes[0]["result"]
        self.assertEqual(rejected["category"], "output_truncated")
        self.assertNotIn("response", rejected)
        self.assertEqual(rejected["usage"]["completion_tokens"], 2)
        valid = probes[1]
        receipt_v2.check_turn(valid["result"], valid["goal"], output_tokens=64)
        self.assertEqual(json.loads(valid["result"]["response"]), {"answer": "5"})
