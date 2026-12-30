"""Regression tests for independent public competition and sealed issue scoring."""

import asyncio
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts import aetheros_portfolio as engine, aetheros_portfolio_score as score
from scripts import aetheros_semantic_session as session
from scripts import aetheros_unified as ui
from test_r56_semantic import fixture


def candidate(i, lines=1):
    p = dict(
        code={"A": f"def f(a):\n    return a+{i}"},
        modules={"a.py": b"candidate"},
        diff=("-old\n+" + str(i) + "\n") * lines,
    )
    return p, [dict(at="A:2", expr=str(i))]


class PortfolioTests(unittest.TestCase):
    def setUp(self):
        self.options = dict(
            rules=[candidate(1, 2), candidate(2), candidate(3)], model=[candidate(4), candidate(5)]
        )

    def test_interleave_and_cap(self):
        picks = list(engine.candidates(self.options, "hybrid"))
        self.assertEqual(
            [(kind, parts[0]["expr"]) for kind, _, parts in picks],
            [("rules", "1"), ("model", "4"), ("rules", "2")],
        )

    def test_dedup_across_producers(self):
        self.options["model"][0] = candidate(1)
        picks = list(engine.candidates(self.options, "hybrid"))
        self.assertEqual([parts[0]["expr"] for _, _, parts in picks], ["1", "2", "5"])

    def test_no_substitution(self):
        self.options["model"] = []
        self.assertEqual(list(engine.candidates(self.options, "model")), [])
        self.assertEqual(len(list(engine.candidates(self.options, "rules"))), 3)

    def run_pool(self, outcomes):
        values = iter(outcomes)

        def attempt(*args):
            error = next(values)
            return dict(executed=error != "incomplete_execution", error=error)

        with patch.object(engine.prior, "attempt", attempt):
            return engine.compete(None, None, None, self.options, "hybrid", None)

    def test_choose_smallest_after_full_execution(self):
        report, p = self.run_pool([None, None, None])
        self.assertEqual(report["choice"], 1)
        self.assertEqual(p, self.options["model"][0][0])
        self.assertEqual(len(report["attempts"]), 3)

    def test_reject_shorter_regression(self):
        report, p = self.run_pool([None, "regression", "wrong_result"])
        self.assertEqual(report["choice"], 0)
        self.assertEqual(p, self.options["rules"][0][0])

    def test_abort_partial_run_even_with_pass(self):
        report, p = self.run_pool([None, "incomplete_execution"])
        self.assertIsNone(p)
        self.assertIsNone(report["choice"])
        self.assertEqual(len(report["attempts"]), 2)

    def test_no_passing_candidate(self):
        report, p = self.run_pool(["wrong_result"] * 3)
        self.assertIsNone(p)

    def test_cannot_mix_strategies(self):
        with self.assertRaises(ValueError):
            ui.Session.prepare(
                SimpleNamespace(cfg=dict(contrast=True, portfolio=True, semantic=True))
            )

    def test_delivery_version(self):
        self.assertEqual(
            ui.delivery_version(dict(portfolio=True, semantic=True, diagnose=True)), "R5-09"
        )

    def test_forbid_hint_fields(self):
        ticket = next(iter(score.read(score.EV / "tickets.json").values()))
        for name in ("path", "symbol", "fixed", "hidden"):
            with self.assertRaises(ValueError):
                score.st.inputs(None, dict(ticket, **{name: "private"}))

    def test_reproduction_needs_all_outcomes(self):
        data, repo = fixture()
        ticket = session.engine.parse(data["ticket"])
        h = data["evidence"]["location"]["probes"][0]
        partial = h["observations"][:-1]
        attempts, hit = engine.locate(repo, ticket, lambda *_: partial)
        self.assertIsNone(hit)
        self.assertTrue(attempts)

    def test_stops_on_first_reproduction(self):
        data, repo = fixture()
        ticket = session.engine.parse(data["ticket"])
        h = data["evidence"]["location"]["probes"][0]
        attempts, hit = engine.locate(repo, ticket, lambda *_: h["observations"])
        self.assertEqual(len(attempts), 1)
        self.assertTrue(hit)

    def test_rule_origin_even_with_model_turn(self):
        data, repo = fixture()
        ticket = session.engine.parse(data["ticket"])
        hit = data["evidence"]["location"]["probes"][0]
        info = dict(samples=[], diagnosis={}, failed=[0], stable=[])
        rows = [dict(error=None, turn={})]
        with (
            patch.object(engine.contrast, "prepare", return_value=info),
            patch.object(engine, "generate", return_value=(self.options, rows)),
            patch.object(
                engine.prior,
                "attempt",
                side_effect=[
                    dict(executed=True, error=e, selected=[])
                    for e in [None, "regression", "regression"]
                ],
            ),
        ):
            rows, p, out = asyncio.run(engine.solve(repo, ticket, hit, object()))
        self.assertEqual(out["attempts"][out["choice"]]["origin"], "rules")
        self.assertTrue(rows[0]["executed"])

    def test_real_workbench_choice_and_replay(self):
        record = score.read(score.EV / "workbench.json")
        points = record["evidence"]["points"]
        self.assertEqual(points["attempts"][points["choice"]]["origin"], "model")
        self.assertTrue(all(item["passed"] for item in record["checks"].values()))
        self.assertIn("已选中", " ".join(ui.intervention_notes(record["summary"])))

    def test_no_second_turn_after_success_or_interruption(self):
        from scripts import aetheros_portfolio_retry as retry

        for executed, error in ((True, None), (False, "incomplete_execution")):
            previous = [dict(executed=executed, error=error)]
            with self.assertRaises(ValueError):
                asyncio.run(retry.correct(None, None, None, {}, previous, [], None, None))

    def test_feedback_sees_public_counterexample(self):
        from scripts import aetheros_portfolio_retry as retry

        first = dict(
            selected=[], error="regression", feedback={"counterexample": {"input": "before"}}
        )
        result = retry.feedback(dict(context="original"), [first], [])
        self.assertEqual(result["stage"], "correct")
        self.assertIn("before", result["context"])
        self.assertIn("regression", result["context"])

    def test_correction_removes_attempted_patches(self):
        from scripts import aetheros_portfolio_retry as retry

        old = [
            dict(
                executed=True,
                error="regression",
                patch=score.fingerprint(self.options["rules"][0][0]["diff"]),
            )
        ]
        with (
            patch.object(engine, "generate", return_value=(self.options, [])),
            patch.object(
                engine.prior, "attempt", return_value=dict(executed=True, error="regression")
            ) as attempt,
        ):
            asyncio.run(retry.correct(None, None, None, {}, old, [], None, None))
        self.assertEqual(attempt.call_count, 2)

    def test_retry_needs_portfolio(self):
        with self.assertRaises(ValueError):
            ui.Session.prepare(SimpleNamespace(cfg=dict(portfolio_retry=True)))


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.data = score.read(score.EV / "batch.json")["cases"]["T09"]
        self.item = score.read(score.EV / "tickets.json")["T09"]
        self.record = self.data["arms"]["hybrid"]

    def test_choice_must_pass(self):
        self.record["choice"] = 1
        with self.assertRaises(ValueError):
            score.audit_arm(self.record, self.item, "hybrid")

    def test_no_extra_execution(self):
        self.record["attempts"].append(deepcopy(self.record["attempts"][0]))
        with self.assertRaises(ValueError):
            score.audit_arm(self.record, self.item, "hybrid")

    def test_no_leaked_model_in_rule_group(self):
        with self.assertRaises(ValueError):
            score.audit_arm(self.record, self.item, "rules")

    def test_reject_altered_diff(self):
        self.record["diff"] += "other"
        with self.assertRaises(ValueError):
            score.audit_arm(self.record, self.item, "hybrid")

    def test_reject_wrong_observation(self):
        self.record["attempts"][0]["observed"][0]["value"] = ["value", None]
        with self.assertRaises(ValueError):
            score.audit_arm(self.record, self.item, "hybrid")

    def test_followup_not_eligible_after_pass(self):
        from scripts.aetheros_portfolio_followup import eligible

        self.assertFalse(eligible(self.data, "hybrid"))
