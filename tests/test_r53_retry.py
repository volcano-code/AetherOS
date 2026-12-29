"""Recovery should follow a rejected edit or a real counterexample, never a held-out label."""

import asyncio
import json
import unittest
from aetheros.history.ten_model import decode
from aetheros.workbench import causal_retry as retry, autopilot
from aetheros.workbench.edit_policy import EditError
from test_r53_agent import edit, out
from test_r5_edit import fixture


class Recovery(unittest.TestCase):
    def setUp(self):
        self.repo, sites = fixture({"maths.py": "def add(x,y):\n    return x-y\n"})
        self.ticket = autopilot.Ticket(
            "add", [[1, 0], [3, 1]], [["value", 1], ["value", 4]], [["value", 1], ["value", 2]]
        )
        self.hit = dict(sites={"A": sites["add"]}, observations=out(1, 2))
        self.prompts = []
        self.executions = []

    def run_case(self, mode, replies, outcomes):
        replies = iter(replies)
        outcomes = iter(outcomes)

        async def ask(prompt):
            self.prompts.append(prompt)
            raw = json.dumps(next(replies))
            return (*decode(prompt, raw, "stop"), dict(response=raw, finish="stop"))

        def execute(program, driver, inputs):
            self.executions.append(program)
            return next(outcomes)

        return asyncio.run(
            retry.solve(self.repo, self.ticket, self.hit, ask, trace=execute, mode=mode)
        )

    def test_free_first_attempt_stops_immediately(self):
        records, solution = self.run_case("guided", [edit("return x+y")], [out(1, 4)])
        self.assertTrue(solution)
        self.assertEqual(len(self.prompts), 1)
        self.assertEqual(records[0]["origin"], "written")
        self.assertIsNone(records[0]["route"])

    def test_falsified_draft_then_model_selection(self):
        rows, solution = self.run_case(
            "guided",
            [edit("return x*y"), dict(pick="M1", prediction="all")],
            [out(0, 3), out(1, 4)],
        )
        self.assertEqual([r["origin"] for r in rows], ["written", "selected"])
        self.assertEqual(self.prompts[-1]["stage"], "reconsider")
        self.assertIn("counterexample", self.prompts[-1]["context"])
        self.assertIn("x + y", self.prompts[-1]["context"])
        self.assertEqual(rows[1]["route"]["pick"], "M1")
        self.assertEqual(rows[1]["route"]["outcome"], "all")
        self.assertEqual(rows[1]["status"], "public_pass")
        self.assertIn("x + y", solution["code"]["A"])

    def test_rules_and_ordered_do_not_claim_a_model_choice(self):
        for name, responses in (("rules", []), ("ordered", [edit("return x-y")])):
            self.prompts.clear()
            rows, solution = self.run_case(name, responses, [out(1, 4)])
            self.assertEqual(len(self.prompts), len(responses))
            self.assertEqual(rows[-1]["origin"], "rule")
            self.assertIsNone(rows[-1]["route"])
            self.assertTrue(solution)

    def test_new_draft_or_malformed_choice_cannot_silently_apply_the_rule(self):
        for route in (dict(pick="write", prediction="partial"), dict(pick="M7", prediction="all")):
            self.executions.clear()
            rows, _ = self.run_case(
                "guided", [edit("return x-y"), route, edit("return y+x")], [out(1, 4)]
            )
            self.assertEqual(rows[1]["origin"], "written")
            self.assertIn("y+x", self.executions[-1].replace(" ", ""))
            self.assertEqual(rows[1]["route"]["pick"], "write")

    def test_no_reproposal_after_identical_executable_syntax(self):
        rows, _ = self.run_case(
            "guided", [edit("return x+y"), edit("return x+y"), edit("return x+y")], [out(1, 3)]
        )
        self.assertEqual(len(self.executions), 1)
        self.assertEqual(len(self.prompts), 3)
        self.assertEqual(rows[2]["error"], "duplicate_ast")

    def test_failed_effect_prediction_reaches_subsequent_edit(self):
        rows, _ = self.run_case(
            "guided",
            [edit("return x-y"), dict(pick="M1", prediction="all"), edit("return y+x")],
            [out(1, 3), out(1, 4)],
        )
        self.assertEqual(rows[1]["route"]["outcome"], "none")
        self.assertIn("prediction", self.prompts[-1]["context"])
        self.assertEqual(len(self.executions), 2)
        self.assertEqual(rows[-1]["status"], "public_pass")

    def test_failed_probes_cannot_become_successes(self):
        rows, solution = self.run_case("rules", [], [None])
        self.assertFalse(solution)
        self.assertEqual(rows[-1]["status"], "inconclusive")
        self.assertFalse(rows[-1]["executed"])
        self.hit.update(observations=out(1, 4))
        with self.assertRaises(EditError):
            self.run_case("guided", [], [])
