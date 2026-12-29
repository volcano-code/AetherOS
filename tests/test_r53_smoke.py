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

    def test_stock_retry_charges_routing_separately_and_preserves_authorship(self):
        common = self.record["steps"][-1]
        bad = dict(common, round=1, format="fix", result="failed", error="regression", failed=1)
        chosen = dict(
            common,
            stage="correct",
            format="option",
            intervention="arithmetic",
            regressed=0,
            repaired=2,
            route=dict(offered=1, choice="M1", error=None, outcome="all", prediction="all"),
        )
        costs = dict(tokens=305, elapsed_ms=730)
        record = dict(
            self.record,
            steps=[bad, chosen],
            requests=[dict(costs, stage=s) for s in ("edit", "reconsider")],
            counts=dict(diagnostics=1, edits=2, written=1, model_executions=1, rule_executions=1),
            method="selected",
            origin="grammar",
        )
        self.outcome["calls"][0][0] = "causal_retry"
        self.assertEqual(smoke.check_retry(record, self.outcome), "stock patch")
        for mutate in (
            lambda r: r.update(origin="model"),
            lambda r: r["steps"][1]["route"].update(choice="M2"),
            lambda r: r["steps"][1]["route"].update(outcome="partial"),
            lambda r: r["steps"][1].update(tokens=610),
            lambda r: r["requests"].pop(),
            lambda r: r["requests"].reverse(),
            lambda r: r["counts"].update(model_executions=2),
        ):
            copy = deepcopy(record)
            mutate(copy)
            with self.assertRaises(ValueError):
                smoke.check_retry(copy, self.outcome)
        chosen.update(format="fix", tokens=610, elapsed_ms=1460)
        chosen.pop("intervention")
        chosen["route"]["choice"] = "write"
        record["requests"].append(dict(costs, stage="correct"))
        record["counts"].update(written=2, model_executions=2, rule_executions=0)
        record.update(method="written", origin="model", tokens=915, elapsed_ms=2190)
        smoke.check_retry(record, self.outcome)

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
