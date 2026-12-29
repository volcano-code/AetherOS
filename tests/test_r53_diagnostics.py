"""Novelty, authorship and counterexamples are not interchangeable."""

from copy import deepcopy
from unittest import TestCase

from scripts import aetheros_causal_diagnostics as pilot, aetheros_causal_regressions as regression


class Regressions(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs = regression.regression_inputs()
        cls.results = regression.prior.read(regression.TARGET)
        cls.pilot = pilot.prior.read(pilot.EV / "records.json")

    def test_original_verdict_and_counterexample_are_both_retained(self):
        actual = pilot.verify()
        self.assertEqual(actual["metrics"]["tasks"], 8)
        self.assertEqual(actual["metrics"]["requests"], 16)
        self.assertEqual(actual["passed"], ["p05", "s02", "s10", "s15"])
        self.assertEqual(actual["s10_errors"], [0, 1, 2])
        self.assertEqual(actual["metrics"]["origins"], dict(rule=3, written=1, selected=0))
        self.assertEqual(
            self.results["callback"]["original"], self.pilot["records"]["s10"]["rows"][-1]["patch"]
        )

    def test_no_editing_the_adverse_callback_or_source_after_grading(self):
        doc = deepcopy(self.pilot)
        doc["challenge"][2] = doc["challenge"][1]
        with self.assertRaises(ValueError):
            pilot.audit(doc, self.inputs)
        doc = deepcopy(self.pilot)
        doc["records"]["s10"]["patch"] += "\n"
        with self.assertRaises(ValueError):
            pilot.audit(doc, self.inputs)

    def test_no_reassigning_a_rule_pass_to_the_model(self):
        data = deepcopy(self.results)
        data["cases"]["F05"]["arm"]["attempts"][0]["origin"] = "written"
        with self.assertRaises(ValueError):
            regression.validate(data, self.inputs)
        doc = deepcopy(self.pilot)
        doc["records"]["p05"]["rows"][-1]["origin"] = "written"
        with self.assertRaises(ValueError):
            pilot.audit(doc, self.inputs)

    def test_changed_anchors_receipts_or_incomplete_checks(self):
        data = deepcopy(self.results)
        data["cases"]["s04"]["held"].pop()
        with self.assertRaises(ValueError):
            regression.validate(data, self.inputs)
        data = deepcopy(self.results)
        data["cases"]["s04"]["hit"] = data["cases"]["p17"]["hit"]
        with self.assertRaises(ValueError):
            regression.validate(data, self.inputs)
        data = deepcopy(self.results)
        data["cases"]["F07"]["calls"].append(data["cases"]["F07"]["calls"][0])
        with self.assertRaises(ValueError):
            regression.validate(data, self.inputs)

    def test_error_moved_does_not_count_as_a_pass(self):
        report = regression.validate(self.results, self.inputs)
        self.assertEqual([r["status"] for r in report.values()], ["passed"] * 3 + ["failed"])
        self.assertEqual(report["F07"], dict(status="failed", runs=3, held=0))
        self.assertEqual(sum(r["held"] for r in report.values()), 22)
        move = self.results["cases"]["F07"]["arm"]["attempts"][0]["movement"]
        self.assertEqual(move, {"source": "A:43", "to": "A:46", "cases": [0, 1, 2]})
