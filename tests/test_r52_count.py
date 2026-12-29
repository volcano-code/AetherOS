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
        receipt = {
            "usage": {"total_tokens": 8, "prompt_tokens": 5, "completion_tokens": 3},
            "elapsed_ms": 17,
        }
        receipt["sha256"] = api["sha"](receipt)
        expected = [["value", 0]] * 4
        got = [{"events": [[2, "line", ""]], "value": ["value", False]} for _ in expected]
        entry = {
            "program": None,
            "attempts": [
                {"turn": receipt, "status": "rejected", "executed": False},
                {
                    "turn": receipt,
                    "patch": "abc",
                    "observed": got,
                    "executed": True,
                    "status": "failed",
                },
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

    def test_confirmation_uses_separate_inputs_and_both_real_request_ledgers(self):
        result = self.count(HERE, extension=True)
        self.assertTrue(12 <= len(result) <= 16)
        primary = self.count(HERE)
        self.assertTrue(all("baseline" not in row for row in result))
        self.assertTrue(all("scoped" not in row for row in primary))
        data = json.loads((HERE / "extension/report.json").read_bytes())
        for arm in ("reliable", "scoped"):
            self.assertEqual(
                sum(r[arm]["requests"] for r in result), data["totals"][arm]["requests"]
            )
        data["adapted_requests"] += 1
        with self.assertRaisesRegex(ValueError, "planner count"):
            self.count(HERE, report=data, extension=True)
        with self.assertRaisesRegex(ValueError, "report"):
            self.count(HERE, report=data)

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

    def test_incomplete_repair_must_pass_public_and_fail_hidden(self):
        api = runpy.run_path(str(HERE / "recount.py"))
        control = json.loads((HERE / "blind/controls.json").read_bytes())["controls"]["F01"]
        api["controls_ok"](control)
        for key in ("before", "after"):
            with self.assertRaisesRegex(ValueError, "calibration"):
                api["controls_ok"](dict(control, mutated=control[key]))

    def test_task_labels_and_paired_wins_cannot_be_swapped_while_preserving_totals(self):
        data = json.loads((HERE / "blind/report.json").read_bytes())
        data["paired"]["independent"]["both"].append("F01")
        with self.assertRaisesRegex(ValueError, "paired outcomes"):
            self.count(HERE, report=data)
        data["tasks"]["F01"]["arms"]["reliable"]["status"] = "passed"
        with self.assertRaisesRegex(ValueError, "per-task result"):
            self.count(HERE, report=data)

    def test_boolean_and_integer_are_not_equivalent(self):
        api = runpy.run_path(str(HERE / "recount.py"))
        self.assertNotEqual(api["sha"]([False]), api["sha"]([0]))

    def test_cannot_claim_more_corrections_or_fewer_unchanged_edits(self):
        for name, version in (("blind", "reliable"), ("extension", "scoped")):
            stats = json.loads((HERE / name / "report.json").read_bytes())
            totals = stats["totals"][version]
            for field in (
                "first_executions",
                "first_pass",
                "complete_rejections",
                "unconfirmed",
                "corrected_after_execution",
                "executed_after_rejection",
                "prompt_tokens",
                "completion_tokens",
                "execution_rate",
                "tasks",
                "paid_calls",
            ):
                previous = totals[field]
                totals[field] += 1
                with self.subTest(name=name, field=field), self.assertRaises(ValueError):
                    self.count(HERE, report=stats, extension=name == "extension")
                totals[field] = previous
            totals["public_effects"]["same_output"] -= 1
            with self.assertRaisesRegex(ValueError, "public effects"):
                self.count(HERE, report=stats, extension=name == "extension")

    def test_verify_failure_labels_and_boolean_counts(self):
        data = json.loads((HERE / "blind/report.json").read_bytes())
        arm = data["tasks"]["F01"]["arms"]["baseline"]
        for change in (
            {"status": "inconclusive"},
            {"executions": False},
            {"errors": []},
            {"selected": []},
            {"requests": 3.0},
        ):
            orig = arm.copy()
            arm.update(change)
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "per-task result"):
                self.count(HERE, report=data)
            arm.update(orig)
