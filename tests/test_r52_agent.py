"""A maximum of one executed patch per edit request. No test backend or local weights needed."""

import asyncio
import json
import unittest
from aetheros.workbench import reliable_agent as agent, autopilot, atomic_edit
from aetheros.history.ten_model import decode
from test_r5_edit import fixture


def outcome(*values):
    return [dict(value=["value", v], events=[[2, "line", ""], [2, "return", ""]]) for v in values]


def answer(text, guard=None):
    def turn(schema):
        content = {}
        for key, p in schema["properties"].items():
            if "python" in p["properties"]:
                content[key] = dict(at="A:2", python=text)
            elif "when" in p["properties"]:
                c, v = guard or ("True", "0")
                content[key] = dict(at="A:2", when=c, value=v)
            else:
                content[key] = dict(at="A:2", expression=text)
        return json.dumps(content)

    return turn


class Correction(unittest.TestCase):
    def setUp(self):
        self.repo, refs = fixture({"price.py": "def plus(x, y):\n    return x - y\n"})
        self.parent = outcome(2, 0, 1)
        self.ticket = autopilot.Ticket(
            "sum should add",
            [[2, 0], [1, 1], [4, 3]],
            [r["value"] for r in outcome(2, 2, 7)],
            [r["value"] for r in self.parent],
        )
        self.hit = dict(sites={"A": refs["plus"]}, observations=self.parent)
        self.prompts = []
        self.programs = []

    def solve(self, replies, traces, *, feedback=None, review=False):
        outputs = iter(replies)

        async def ask(q):
            self.prompts.append(q)
            item = next(outputs)
            if callable(item):
                item = item(q["schema"])
            raw, finish = item if isinstance(item, tuple) else (item, "stop")
            return (*decode(q, raw, finish), dict(response=raw, finish=finish))

        def run(text, driver, rows):
            self.programs.append(text)
            self.assertEqual(rows, self.ticket.inputs)
            self.assertEqual(driver, "return plus(*x)")
            return next(records)

        records = iter(traces)
        return asyncio.run(
            agent.solve(
                self.repo,
                self.ticket,
                self.hit,
                ask,
                trace=None if review else run,
                feedback=feedback,
            )
        )

    def test_reject_copy_then_regression_then_changed_hypothesis(self):
        wrong = outcome(0, 1, 12)
        rows, p = self.solve(
            [answer("return x - y"), answer("return x * y"), answer("return x + y")],
            [wrong, outcome(2, 2, 7)],
        )
        self.assertEqual([r["stage"] for r in rows], ["edit", "correct", "correct"])
        self.assertEqual([r["executed"] for r in rows], [False, True, True])
        self.assertIn("unchanged", self.prompts[1]["context"])
        self.assertIn("regression", self.prompts[2]["context"].lower())
        self.assertIn("x * y", self.prompts[2]["context"])
        self.assertEqual(rows[1]["feedback"]["regressed"], [0])
        self.assertEqual(rows[2]["feedback"]["repaired"], [1, 2])
        self.assertEqual(rows[2]["status"], "public_pass")
        self.assertIn("return x + y", p["code"]["A"])

    def test_duplicate_tree_and_repeated_feedback(self):
        rows, p = self.solve(
            [answer("return x - y + 0"), answer("return ((x-y) +0)"), answer("return y - x")],
            [self.parent, outcome(-2, 0, -1)],
        )
        self.assertIsNone(p)
        self.assertEqual(rows[0]["error"], "ineffective_output")
        self.assertIn("ineffective_output", self.prompts[1]["context"])
        self.assertIn("duplicate_ast", [e["error"] for e in rows[1]["candidates"]])
        self.assertEqual(len(self.programs), 2)
        self.assertEqual(len(self.prompts), 3)

    def test_guard_can_rescue_syntax_only_when_it_passes_the_same_checks(self):
        rows, p = self.solve([answer("return x + )", ("y != 0", "x + y"))], [outcome(2, 2, 7)])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["selected"], "guard")
        self.assertIn("if y != 0:", p["code"]["A"])
        self.assertEqual(len(self.programs), 1)

    def test_invalid_response_and_truncation_never_partially_execute(self):
        rows, p = self.solve(
            ["{} trailing", ('{"fix":', "length"), answer("return x+y")], [outcome(2, 2, 7)]
        )
        self.assertEqual([r["error"] for r in rows], ["invalid_reply", "output_truncated", None])
        self.assertIsNotNone(p)
        self.assertEqual(len(self.programs), 1)

    def test_repair_complete_fenced_json_not_partial(self):
        def wrapped(schema):
            return "```json\n" + answer("return x + y")(schema) + "\n```"

        rows, _ = self.solve([wrapped], [outcome(2, 2, 7)])
        self.assertEqual(rows[0]["repairs"], ["json_fence"])
        self.assertTrue(rows[0]["executed"])

    def test_unconfirmed_observations_never_count_and_stop(self):
        for observed in (None, [], outcome(2, 2), [{}, {}, {}], outcome(2, 2, 7, 7)):
            with self.subTest(observed=observed):
                rows, p = self.solve([answer("return x+y")], [observed])
                self.assertEqual(len(rows), 1)
                self.assertFalse(rows[0]["executed"])
                self.assertEqual(rows[0]["status"], "inconclusive")
                self.assertIsNone(p)

    def test_block_repeated_bad_candidates_without_forgetting_why(self):
        rows, proposal = self.solve(
            [answer("return missing + y"), answer("return (missing + y)"), answer("x + y")],
            [outcome(2, 2, 7)],
        )
        self.assertEqual(rows[0]["error"], "unknown_name")
        self.assertEqual(rows[1]["error"], "duplicate_rejection")
        self.assertIn("missing", self.prompts[2]["context"])
        self.assertIn("unknown_name", self.prompts[2]["context"])
        self.assertIsNotNone(proposal)

    def test_different_variable_is_a_real_alternative_to_a_failed_one(self):
        rows, proposal = self.solve(
            [answer("return x"), answer("return y")], [self.parent, outcome(2, 2, 7)]
        )
        self.assertEqual(len(rows), 2)
        self.assertIsNotNone(proposal)

    def test_reversing_comparison_spelling_does_not_revive_the_same_hypothesis(self):
        rows, _ = self.solve(
            [answer("return x < y"), answer("return y > x"), answer("return x + y")],
            [self.parent, outcome(2, 2, 7)],
        )
        self.assertEqual(rows[1]["error"], "duplicate_hypothesis")
        self.assertFalse(rows[1]["executed"])

    def test_a_new_constant_can_repair_an_ineffective_boundary(self):
        rows, p = self.solve(
            [answer("return y * 0 + x - y"), answer("return y * 2 + x - y")],
            [self.parent, outcome(2, 2, 7)],
        )
        self.assertTrue(all(r["executed"] for r in rows))
        self.assertIsNotNone(p)

    def test_report_a_new_exception_and_repeated_result(self):
        broken = outcome(2, 0, 7)
        broken[1] = dict(
            value=["error", "ValueError"], events=[[2, "line", ""], [2, "exception", "ValueError"]]
        )
        rows, _ = self.solve(
            [answer("return x // y"), answer("return x % y"), answer("x+y")],
            [broken, broken, outcome(2, 2, 7)],
        )
        self.assertEqual([r["error"] for r in rows], ["runtime_error", "repeated_output", None])
        self.assertEqual(rows[0]["feedback"]["counterexample"]["exception_path"], [2])
        self.assertIn("ValueError", self.prompts[1]["context"])

    def test_even_incomplete_repeated_syntax_is_tracked(self):
        rows, _ = self.solve(
            [answer("return (x +"), answer(" return (x + "), answer("x + y")], [outcome(2, 2, 7)]
        )
        self.assertEqual([s["error"] for s in rows], ["compile_error", "duplicate_rejection", None])
        self.assertIn("compile_error", self.prompts[-1]["context"])

    def test_no_guessing_if_the_original_witness_is_missing_or_not_reproduced(self):
        for observations in ([], outcome(2, 2, 7), outcome(1, 0, 1)):
            self.hit["observations"] = observations
            with self.assertRaisesRegex(atomic_edit.EditError, "invalid_parent"):
                self.solve([], [])
        self.assertFalse(self.prompts)

    def test_truncation_reduces_the_following_output_contract(self):
        rows, _ = self.solve([('{"fix":{}', "length"), answer("return x+y")], [outcome(2, 2, 7)])
        first, second = (q["schema"]["properties"] for q in self.prompts)
        self.assertGreater(len(first), len(second))
        self.assertEqual(len(rows), 2)

    def test_only_the_local_signature_and_relevant_exception_site_are_shared(self):
        repo, refs = fixture(
            {
                "f.py": """def add(x, cap='private-default'):
    return x

def route(x,cap):
    return add(x)

def unrelated(y):
    return y
"""
            }
        )
        sites = {"A": refs["route"]}
        hit = dict(
            sites=sites,
            observations=[
                dict(
                    value=["error", "TypeError"],
                    events=[[2, "exception", "KeyError"], [2, "exception", "TypeError"]],
                    frames=[[2, {"x": "int"}]],
                )
            ],
        )
        hints = agent._ground(repo, hit, atomic_edit.sources(repo, sites))
        self.assertIn("add(x, cap=...)", hints)
        self.assertEqual(hints.count("A:2"), 1)
        self.assertNotIn("unrelated", hints)
        self.assertNotIn("private-default", hints)

    def test_irrelevant_anchors_are_not_offered_or_guessed(self):
        repo, refs = fixture(
            {"x.py": "def plus(x,y):\n    if x:\n        return x-y\n    return 0\n"}
        )
        hit = {"sites": {"A": refs["plus"]}, "observations": outcome(2, 0, 1)}
        for v in hit["observations"]:
            v["events"].append([3, "line", ""])
        prompt = agent.prompt(self.ticket, atomic_edit.sources(repo, hit["sites"]), hit, [], None)
        self.assertEqual(
            prompt["schema"]["properties"]["fix"]["properties"]["at"]["enum"], ["A:2", "A:3"]
        )
        self.assertNotIn("A:4", prompt["context"])
        self.assertNotIn("return ENTRY", prompt["context"])

    def test_static_review_and_native_negative_memory(self):
        rows, proposal = self.solve([answer("return x * y")], [], review=True)
        self.assertEqual(rows[-1]["status"], "review")
        self.assertFalse(rows[-1]["executed"])
        feedback = dict(
            failed=1,
            total=2,
            tests=["sum"],
            changes=["return x * y"],
            syntax=agent.recovery_agent.syntax(proposal["code"]),
        )
        rows, p = self.solve(
            [answer("return x*y"), answer("return x+y")], [], review=True, feedback=feedback
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["stage"], "correct")
        self.assertIn("return x+y", p["code"]["A"])
        self.assertFalse(self.programs)
