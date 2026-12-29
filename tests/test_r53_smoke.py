"""Verify the diagnostic workbench receipt independently of browser automation."""

from copy import deepcopy
from unittest import TestCase

from scripts import aetheros_causal_smoke as smoke


class Trace(TestCase):
    def setUp(self):
        common = dict(tokens=305, elapsed_ms=730, anchors=["A:2"], error=None)
        self.record = dict(
            model="q8",
            patch="stock patch",
            tokens=610,
            elapsed_ms=1460,
            steps=[
                dict(
                    common,
                    round=1,
                    stage="diagnose",
                    executed=False,
                    result="diagnosed",
                    tool="data",
                    fault="computation",
                    evidence=dict(failed=2, stable=1),
                ),
                dict(common, round=2, stage="edit", executed=True, result="public_pass", failed=0),
            ],
            counts=dict(diagnostics=1, edits=1, model_executions=1, rule_executions=0),
        )
        self.outcome = dict(
            public=1,
            independent=2,
            replayed=True,
            calls=[[k, 200] for k in ("causal", "test", "accept", "bundle")],
        )

    def test_initial_probe_does_not_count_as_model_execution(self):
        self.assertEqual(smoke.check(self.record, self.outcome), "stock patch")
        for alter in (
            lambda v: v["steps"][0].update(executed=True),
            lambda v: v["steps"][0].update(tokens=0),
            lambda v: v["steps"][0].update(stage="reconsider"),
            lambda v: v["steps"][1].update(result="failed"),
            lambda v: v["steps"][1].update(elapsed_ms=True),
            lambda v: v.update(tokens=305),
            lambda v: v.update(elapsed_ms=1461),
            lambda v: v["counts"].update(rule_executions=1),
            lambda v: v["steps"].reverse(),
        ):
            bad = deepcopy(self.record)
            alter(bad)
            with self.assertRaises(ValueError):
                smoke.check(bad, self.outcome)

    def test_exact_approval_order(self):
        for change in (
            dict(independent=0),
            dict(replayed=False),
            dict(calls=self.outcome["calls"][:2]),
        ):
            with self.assertRaises(ValueError):
                smoke.check(self.record, dict(self.outcome, **change))

    def test_execution_reopens_diagnosis_once(self):
        plan, edit = self.record["steps"]
        self.record.update(
            tokens=1220,
            elapsed_ms=2920,
            steps=[
                plan,
                dict(edit, failed=1, result="failed", error="regression"),
                dict(plan, stage="reconsider", round=3),
                dict(edit, stage="correct", round=4),
            ],
        )
        self.record["counts"].update(edits=2, model_executions=2, diagnostics=2)
        smoke.check(self.record, self.outcome)
        self.record["steps"][1].update(executed=False, result="rejected")
        self.record["counts"].update(model_executions=1)
        with self.assertRaises(ValueError):
            smoke.check(self.record, self.outcome)
