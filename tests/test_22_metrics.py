"""Never credit a public pass, a historical miss or a rule recovery to a model."""

from unittest import TestCase
from test_22_study import example
from test_22_recovery import BAD, GOOD
import test_nineteen_policy as prior


class Metrics(TestCase):
    def test_score_counts_receipts_not_public_claims(self):
        from aetheros.history import study_score as s

        _, _, record, _, _, _ = example()
        arm = record["audit"]["arms"]["agent"]
        passed = s.item(arm, dict(status="passed", origin="model"), True)
        self.assertTrue(passed["recovered"])
        self.assertEqual(passed["model_executions"], 2)
        self.assertEqual(passed["requests"], 3)
        self.assertTrue(passed["first_failed"])
        self.assertTrue(passed["remaining"])
        failed = s.item(arm, dict(status="hidden_failed", origin="model"), True)
        self.assertFalse(failed["recovered"])
        self.assertEqual(failed["failure"], "hidden_failed")
        with self.assertRaises(ValueError):
            s.item(arm, dict(status="passed", origin="grammar"), True)

    def test_execution_rate_retains_every_refusal(self):
        from aetheros.history import study_score as s

        results = []
        for replies in (
            [prior.DIAG, GOOD],
            [prior.DIAG, BAD, None, None],
            [prior.DIAG, None, None, GOOD],
        ):
            _, _, record, _, _, _ = example(replies)
            arm = record["audit"]["arms"]["agent"]
            results.append(
                s.item(arm, dict(status="passed", origin=arm["decision"]["origin"]), True)
            )
        summary = s.totals(results)
        self.assertEqual(summary["independent"], 3)
        self.assertEqual(summary["model"], 2)
        self.assertEqual(summary["rules"], 1)
        self.assertEqual(summary["recovered"], 0)
        self.assertEqual(summary["first_failed"], 1)
        self.assertEqual(summary["rule_recovery"], 1)
        self.assertEqual(summary["edit_requests"], 7)
        self.assertEqual(summary["model_executions"], 3)
        self.assertEqual(summary["executed_tasks"], 3)
        self.assertEqual(summary["execution_rate"], round(3 / 7, 4))

    def test_pairs_and_descriptive_interval_keep_full_denominator(self):
        from aetheros.history import study_score as s

        result = s.pairs(
            {
                str(i): {
                    "arms": {
                        "agent": dict(independent=i % 2 == 0, source="model"),
                        "rules": dict(independent=i < 2),
                    }
                }
                for i in range(5)
            },
            "agent",
            "rules",
        )
        self.assertEqual(
            result,
            dict(
                both=["0"],
                neither=["3"],
                left_only=["2", "4"],
                right_only=["1"],
                net=1,
                direct_left_only=["2", "4"],
            ),
        )
        self.assertEqual(s.wilson(12, 24), [0.3143, 0.6857])
        self.assertEqual(s.wilson(0, 1)[0], 0)
        self.assertIsNone(s.wilson(0, 0))
        with self.assertRaises(ValueError):
            s.wilson(2, 1)
