"""Evidence, authorship, reranking and bounded execution for expression repair."""

import asyncio
import json
import unittest

from aetheros.history.ten_model import decode
from aetheros.workbench import causal_search as search, autopilot
from aetheros.workbench.edit_policy import EditError
from test_r53_agent import out
from test_r5_edit import fixture


def draft(fix, alternative=None, at="A:2"):
    return dict(fix=dict(at=at, expr=fix), other=dict(at=at, expr=alternative or fix))


class Search(unittest.TestCase):
    def setUp(self):
        self.repo, refs = fixture({"maths.py": "def add(x,y):\n    return x-y\n"})
        self.ticket = autopilot.Ticket(
            "add", [[1, 0], [3, 1]], [["value", 1], ["value", 4]], [["value", 1], ["value", 2]]
        )
        self.hit = dict(sites={"A": refs["add"]}, observations=out(1, 2))
        self.prompts = []
        self.executed = []

    def invoke(self, mode, replies, outcomes):
        replies, outcomes = iter(replies), iter(outcomes)

        async def ask(p):
            self.prompts.append(p)
            raw = json.dumps(next(replies))
            return (*decode(p, raw, "stop"), dict(response=raw, finish="stop"))

        def execute(program, driver, x):
            self.executed.append(program)
            return next(outcomes)

        return asyncio.run(
            search.solve(self.repo, self.ticket, self.hit, ask, trace=execute, mode=mode)
        )

    def test_model_output_is_checked_even_when_the_other_answer_is_correct(self):
        rows, p = self.invoke("adaptive", [draft("x - y", "x+y")], [out(1, 4)])
        self.assertEqual(rows[0]["origin"], "written")
        self.assertEqual(rows[0]["selected"], "other")
        self.assertEqual(rows[0]["candidates"][0]["error"], "unchanged")
        self.assertEqual(rows[0]["evidence"]["stable"], [0])
        self.assertIn("x + y", p["code"]["A"])
        request = self.prompts[0]
        self.assertNotIn("A:2 |", request["context"])
        self.assertIn("return x - y", request["context"])
        self.assertLessEqual(
            search._size(request["system"] + "\n" + request["context"]), search.BUDGET
        )

    def test_no_fake_author_or_model_decision(self):
        rows, p = self.invoke("rules", [], [out(1, 4)])
        self.assertTrue(p)
        self.assertEqual(rows[0]["origin"], "rule")
        self.assertEqual(self.prompts, [])
        self.assertIsNone(rows[0]["turn"])

    def test_a_real_failure_results_in_one_separate_rule_slot(self):
        rows, p = self.invoke("adaptive", [draft("x * y")], [out(0, 3), out(1, 4)])
        self.assertEqual([r["origin"] for r in rows], ["written", "rule"])
        self.assertEqual(len(self.prompts), 1)
        self.assertEqual(len(self.executed), 2)
        self.assertIn("x + y", p["code"]["A"])
        self.assertEqual(rows[0]["feedback"]["regressed"], [0])

    def test_rejected_response_does_not_consume_an_execution(self):
        rows, p = self.invoke("adaptive", [{"invalid": "x"}], [out(1, 4)])
        self.assertEqual(rows[0]["error"], "invalid_reply")
        self.assertEqual(rows[1]["origin"], "rule")
        self.assertEqual(len(self.executed), 1)
        self.assertTrue(p)

    def test_counterexample_survives_a_second_wrong_intervention(self):
        rows, p = self.invoke(
            "adaptive", [draft("x*y"), draft("y+x")], [out(0, 3), out(1, 3), out(1, 4)]
        )
        self.assertEqual(len(rows), 3)
        self.assertIn("counterexample", self.prompts[-1]["context"])
        self.assertEqual(rows[2]["origin"], "written")
        self.assertIsNotNone(p)

    def test_bad_parent_aborts_before_any_prompt(self):
        self.hit["observations"][0]["events"] = []
        with self.assertRaises(EditError):
            self.invoke("adaptive", [], [])
        self.assertEqual(self.prompts, [])

    def test_incomplete_trace_is_never_a_success(self):
        rows, p = self.invoke("adaptive", [draft("x+y")], [None])
        self.assertIsNone(p)
        self.assertEqual(rows[-1]["status"], "inconclusive")
        self.assertEqual(len(self.executed), 1)

    def test_original_and_failed_syntax_are_not_executed_again(self):
        rows, p = self.invoke(
            "adaptive", [draft("x+y"), draft("x + y"), draft("x + y")], [out(1, 3), out(1, 3)]
        )
        self.assertIsNone(p)
        self.assertEqual(rows[-1]["error"], "duplicate_ast")
        self.assertLessEqual(len(self.executed), 2)

    def test_schema_restricts_anchors_to_observed_failures(self):
        rows, _ = self.invoke("adaptive", [draft("x+y", at="B:2")], [out(1, 4)])
        self.assertEqual(rows[0]["error"], "invalid_reply")
        self.assertEqual(
            self.prompts[0]["schema"]["properties"]["fix"]["properties"]["at"]["enum"], ["A:2"]
        )
