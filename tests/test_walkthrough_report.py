"""Replay published observations without a browser, model or Docker daemon."""

import json
import unittest

from scripts import aetheros_review_report as report


class WalkthroughReportTests(unittest.TestCase):
    def setUp(self):
        self.cases = json.loads(report.FIXTURES.read_bytes())
        self.after = json.loads((report.EVIDENCE / "after/result.json").read_bytes())

    def test_frozen_summary_and_scripted_outcomes(self):
        result = report.summarize()
        self.assertEqual(result, json.loads((report.EVIDENCE / "summary.json").read_bytes()))
        self.assertEqual(result["participants"], 0)
        self.assertEqual(result["recommendation"], "keep")
        self.assertEqual(result["before"]["warned"], 0)
        self.assertEqual(result["after"]["warned"], 4)
        self.assertEqual(result["after"]["false_alarms"], 0)

    def test_labels_are_independent_of_rendered_hint(self):
        self.cases[0]["same"] = False
        with self.assertRaises(ValueError):
            report.counts(self.cases, self.after)

    def test_control_cannot_change_between_measurements(self):
        for key, value in (("width", 800), ("diff_sha256", "0"*64), ("after", "1"*64),
                           ("dispatches", 1), ("receipts", 0), ("status", "approved")):
            with self.subTest(key=key):
                row = self.after["rows"][0]
                original = row[key]
                row[key] = value
                with self.assertRaises(ValueError):
                    report.counts(self.cases, self.after)
                row[key] = original

    def test_unverified_delivery_cannot_count_as_accepted(self):
        row = json.loads((report.EVIDENCE / "delivery/result.json").read_bytes())
        row["checks"]["independent"]["matched"] -= 1
        with self.assertRaises(ValueError):
            report.delivery(row)
