"""Check the actual approval order, policy and usage before replaying the stock demo."""

from copy import deepcopy
import json
import unittest

from scripts import aetheros_reliable_smoke as smoke


class StockDemo(unittest.TestCase):
    @staticmethod
    def read(action):
        data = json.loads((smoke.SOURCE / (action + ".json")).read_bytes())
        return data["summary"], data["outcome"]

    def test_compare_independent_browser_runs_and_reject_swapped_policy(self):
        original = []
        for mode, other in (("reliable", "scoped"), ("scoped", "reliable")):
            summary, outcome = self.read(mode)
            original.append(smoke.check(summary, outcome, action=mode))
            with self.assertRaises(ValueError):
                smoke.check(summary, outcome, action=other)
            calls = outcome["calls"]
            for altered in (calls[:-1], [calls[i] for i in (0, 2, 1, 3)], calls + [calls[-1]]):
                with self.assertRaises(ValueError):
                    smoke.check(summary, dict(outcome, calls=altered), action=mode)
            with self.assertRaises(ValueError):
                smoke.check(summary, dict(outcome, replayed=False), action=mode)
        self.assertTrue(original[0])
        self.assertEqual(original[0], original[1])

    def test_cannot_count_rule_fallback_or_partial_execution_as_a_model_success(self):
        summary, outcome = self.read("scoped")
        for change in (
            dict(elapsed_ms=True),
            dict(tokens=0),
            dict(model="off"),
            dict(counts=dict(summary["counts"], rule_executions=1)),
            dict(steps=summary["steps"] * 2),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                smoke.check(dict(summary, **change), outcome, action="scoped")
        for change in (
            dict(executed=1),
            dict(failed=False),
            dict(failed=1),
            dict(result="inconclusive"),
        ):
            other = deepcopy(summary)
            other["steps"][-1].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                smoke.check(other, outcome, action="scoped")
