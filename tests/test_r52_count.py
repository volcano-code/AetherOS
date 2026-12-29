"""Reproduce the primary endpoints with no AetherOS imports or model code."""

import json
from pathlib import Path
import runpy
import unittest


HERE = Path(__file__).resolve().parents[1] / "docs/evidence/r5-02"


class CountTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.count = staticmethod(runpy.run_path(str(HERE / "recount.py"))["recount"])

    def test_execution_requires_external_trace_and_typed_outputs(self):
        api = runpy.run_path(str(HERE / "recount.py"))
        receipt = {"usage": {"total_tokens": 8}, "elapsed_ms": 17}
        receipt["sha256"] = api["sha"](receipt)
        expected = [["value", 0]] * 4
        got = [{"events": [[2, "line", ""]], "value": ["value", False]} for _ in expected]
        entry = {
            "program": None,
            "attempts": [
                {"turn": receipt, "status": "rejected", "executed": False},
                {"turn": receipt, "patch": "abc", "observed": got, "executed": True},
            ],
        }
        total = api["count_arm"](entry, "reliable", expected, iter([{"observed": got}]))
        self.assertEqual((total["requests"], total["executions"], total["public"]), (2, 1, 0))
        with self.assertRaisesRegex(ValueError, "trace"):
            api["count_arm"](entry, "reliable", expected, iter([{"observed": got[:3]}]))
        with self.assertRaisesRegex(ValueError, "different execution"):
            api["count_arm"](
                entry,
                "reliable",
                expected,
                iter([{"observed": [dict(row, value=expected[0]) for row in got]}]),
            )

    def test_separate_public_execution_from_independent_pass(self):
        result = self.count(HERE)
        saved = json.loads((HERE / "blind/report.json").read_bytes())
        self.assertEqual(len(result), 24)
        for arm in ("baseline", "reliable"):
            metrics = saved["totals"][arm]
            for field in (
                "requests",
                "executions",
                "coverage",
                "public",
                "independent",
                "tokens",
                "model_ms",
            ):
                self.assertEqual(sum(r[arm][field] for r in result), metrics[field])

    def test_disagree_with_an_inflated_report(self):
        data = json.loads((HERE / "blind/report.json").read_bytes())
        data["totals"]["reliable"]["executions"] += 1
        with self.assertRaisesRegex(ValueError, "executions"):
            self.count(HERE, report=data)

    def test_forbid_extra_hidden_receipts(self):
        data = json.loads((HERE / "blind/report.json").read_bytes())
        data["observations"]["F99"] = {"reliable": [["value", True]]}
        with self.assertRaisesRegex(ValueError, "observations"):
            self.count(HERE, report=data)

    def test_boolean_and_integer_are_not_equivalent(self):
        api = runpy.run_path(str(HERE / "recount.py"))
        self.assertNotEqual(api["sha"]([False]), api["sha"]([0]))
