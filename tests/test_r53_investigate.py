"""Counterfactuals are labeled, costed and excluded from delivered modifications."""

import asyncio
import json
from unittest import TestCase

from aetheros.history.ten_model import decode
from aetheros.workbench import causal_investigate as agent
from test_r53_evidence import events
from test_r53_interventions import mode, scenario, repaired, convert, moved
from test_r53_translation import example
from test_r53_search import draft


def mixed():
    return scenario(
        "def f(n):\n    if n < 5:\n        return 1\n    return 0",
        "Include values on the boundary.",
        [[5], [4], [6]],
        [events(2, 4), events(2, 3, outcome=1), events(2, 4)],
        [["value", 1], ["value", 1], ["value", 0]],
    )


def inversion():
    return [events(2, 3, outcome=1), events(2, 4), events(2, 3, outcome=1)]


def blocked():
    return dict(
        status="rejected", error="compile_error", executed=False, candidates=[], origin="written"
    )


class Investigation(TestCase):
    def run_trial(self, case, replies, outcomes, mode="adaptive", prior=None):
        self.calls, self.programs = [], []
        responses = iter(outcomes)
        models = iter(replies)

        async def ask(p):
            self.calls.append(p)
            raw = json.dumps(next(models))
            return (*decode(p, raw, "stop"), dict(response=raw, finish="stop"))

        def run(program, driver, inputs):
            self.programs.append(program)
            return next(responses)

        return asyncio.run(
            agent.recover(*case, [blocked()] if prior is None else prior, ask, trace=run, mode=mode)
        )

    def test_rerun_after_diagnostic_success_and_separate_causal_evidence(self):
        seed = mode()
        diag, row, patch = self.run_trial(seed, [], [repaired(), repaired()])
        self.assertEqual(row["origin"], "rule")
        self.assertIsNone(row["turn"])
        self.assertEqual(len(diag["probes"]), 1)
        self.assertEqual(row["status"], "public_pass")
        self.assertIn("and False", self.programs[0])
        self.assertNotIn("and False", self.programs[1])
        self.assertIsNotNone(patch)
        _, again, missing = self.run_trial(seed, [], [repaired(), seed[2]["observations"]])
        self.assertEqual(again["status"], "failed")
        self.assertIsNone(missing)

    def test_reach_a_conversion_then_repair_the_argument_not_the_branch(self):
        fixed = [events(2, 3, 4, 5, outcome=x) for x in (["red", 0], ["blue", 0], ["red", 33])]
        diag, row, p = self.run_trial(convert(), [], [moved(), fixed], "rules", prior=[])
        self.assertEqual(row["kind"], "numeric_default")
        self.assertEqual(diag["probes"][0]["new_error_at"], "A:3")
        self.assertEqual(len(self.programs), 2)
        self.assertEqual(self.calls, [])
        self.assertIn("digits is None", p["diff"])

    def test_translate_only_on_observed_consistent_source_exceptions(self):
        diag, row, p = self.run_trial(
            example(),
            [],
            [
                [
                    events(2, 4, 5, 7, (7, "InputError"), exc="InputError"),
                    events(2, 4, 5, 8, outcome=3),
                ]
            ],
        )
        self.assertEqual(diag["probes"], [])
        self.assertEqual(
            diag["exception"], dict(source="ParseError", target="InputError", at="A:4")
        )
        self.assertEqual(row["kind"], "translate_error")
        self.assertTrue(p)
        self.assertEqual(len(self.programs), 1)

    def test_mixed_causal_effect_prompts_a_new_model_edit(self):
        good = [events(2, 3, outcome=1), events(2, 3, outcome=1), events(2, 4, outcome=0)]
        diag, row, p = self.run_trial(mixed(), [draft("not n < 5", "n <= 5")], [inversion(), good])
        context = self.calls[0]["context"]
        self.assertIn("compile_error", context)
        self.assertIn("repaired=[0]", context)
        self.assertIn("regressed=[1, 2]", context)
        self.assertEqual(row["origin"], "written")
        self.assertEqual(row["candidates"][0]["error"], "diagnostic_only")
        self.assertEqual(len(self.programs), 2)
        self.assertIn("n <= 5", p["diff"])
        self.assertEqual(row["status"], "public_pass")
        self.assertTrue(diag["probes"])

    def test_never_execute_probes_as_solutions_or_ask_in_rules_only_mode(self):
        for expression in ("not n < 5", "True", "n < 5 or True"):
            with self.subTest(expression=expression):
                _, row, p = self.run_trial(mixed(), [draft(expression)], [inversion()])
                self.assertIsNone(p)
                self.assertFalse(row["executed"])
        _, row, p = self.run_trial(mixed(), [], [inversion()], "rules")
        self.assertIsNone(p)
        self.assertIsNone(row)
        self.assertEqual(self.calls, [])

    def test_no_retry_of_an_inconclusive_or_successful_slot(self):
        for state in ("public_pass", "inconclusive"):
            with self.subTest(state=state):
                info, r, p = self.run_trial(mode(), [], [], prior=[dict(blocked(), status=state)])
                self.assertFalse(info["probes"])
                self.assertIsNone(r)
                self.assertIsNone(p)
                self.assertFalse(self.calls)
        info, r, p = self.run_trial(mode(), [], [None])
        self.assertEqual(info["probes"][0]["status"], "inconclusive")
        self.assertIsNone(r)
        self.assertIsNone(p)
