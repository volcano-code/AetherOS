"""Only the diagnostic tool runs during planning. A complete public run is mandatory."""

import asyncio
from contextlib import contextmanager
from copy import deepcopy
import json
import unittest

from aetheros.history.ten_model import decode
from aetheros.workbench import autopilot, causal_agent as agent
from aetheros.workbench.edit_policy import EditError
from test_r5_edit import fixture


def out(*values):
    return [dict(value=["value", v], events=[[2, "line", ""], [2, "return", ""]]) for v in values]


def plan(fault="computation", tool="data"):
    return dict(
        at="A:2", fault=fault, tool=tool, goal="number", invariant="combine the two operands"
    )


def edit(py, other=None):
    return {"fix": dict(at="A:2", python=py), "other": dict(at="A:2", python=other or py)}


class Reasoning(unittest.TestCase):
    def setUp(self):
        self.repo, sites = fixture({"maths.py": "def add(x,y):\n    return x-y\n"})
        self.ticket = autopilot.Ticket(
            "add the numbers",
            [[1, 0], [3, 1]],
            [r["value"] for r in out(1, 4)],
            [r["value"] for r in out(1, 2)],
        )
        self.hit = dict(sites={"A": sites["add"]}, observations=out(1, 2))
        self.requests = []
        self.runs = []
        self.effects = []

    def solve(self, replies, observations, **kwargs):
        q = iter(replies)
        v = iter(observations)

        async def ask(request):
            self.requests.append(request)
            response = next(q)
            text, finish = (
                response if isinstance(response, tuple) else (json.dumps(response), "stop")
            )
            return (*decode(request, text, finish), dict(response=text, finish=finish))

        def trace(text, driver, rows):
            self.runs.append(text)
            return next(v)

        @contextmanager
        def effect(name):
            self.effects.append(name)
            yield

        return asyncio.run(
            agent.solve(
                self.repo,
                self.ticket,
                self.hit,
                ask,
                effect=effect,
                trace=kwargs.pop("trace", trace),
                **kwargs,
            )
        )

    def test_ablation_runs_the_same_editor_without_diagnostic_calls(self):
        rows, p = self.solve(
            [edit("return x*y"), edit("return x+y")], [out(0, 3), out(1, 4)], diagnostic=False
        )
        self.assertEqual(self.effects, ["edit", "candidate", "correct", "candidate"])
        self.assertEqual([r["diagnostic"] for r in rows], [0, 0])
        self.assertIn("regression", self.requests[-1]["context"])
        self.assertIsNotNone(p)

    def test_diagnosis_grounds_tool_before_fix(self):
        before = deepcopy(self.hit)
        rows, proposal = self.solve([plan(), edit("return x+y")], [out(1, 4)])
        self.assertEqual(self.hit, before)
        self.assertEqual(self.effects, ["diagnose", "edit", "candidate"])
        self.assertEqual(rows[0]["evidence"]["reads"], ["x", "y"])
        self.assertEqual(rows[0]["evidence"]["failed"], [1])
        self.assertFalse(rows[0]["executed"])
        self.assertIn("combine the two operands", self.requests[1]["context"])
        self.assertIn("reads", self.requests[1]["context"])
        self.assertEqual(rows[-1]["status"], "public_pass")
        self.assertIn("return x+y", proposal["code"]["A"])

    def test_counterexample_triggers_new_tool_and_rejects_a_repeat(self):
        rows, p = self.solve(
            [
                plan(),
                edit("return x*y"),
                plan("boundary", "branch"),
                edit("return (x*y)", "return x+y"),
            ],
            [out(0, 3), out(1, 4)],
        )
        self.assertEqual(
            self.effects, ["diagnose", "edit", "candidate", "reconsider", "correct", "candidate"]
        )
        self.assertIn("regression", self.requests[2]["context"].lower())
        self.assertIn("counterexample", self.requests[3]["context"])
        self.assertEqual(rows[1]["feedback"]["regressed"], [0])
        self.assertIn("edges", rows[2]["evidence"])
        self.assertEqual(rows[3]["candidates"][0]["error"], "duplicate_ast")
        self.assertEqual(rows[3]["selected"], "other")
        self.assertNotIn("x*y", p["code"]["A"])

    def test_format_rejected_then_ineffective_edit_then_budget(self):
        rows, p = self.solve(
            [plan(), ("{}", "length"), edit("return x-y+0"), plan(), edit("return (x-y)+0")],
            [out(1, 2)],
        )
        self.assertIsNone(p)
        self.assertEqual(len(self.requests), 5)
        self.assertEqual(len(self.runs), 1)
        self.assertEqual(rows[1]["error"], "output_truncated")
        self.assertEqual(rows[-1]["error"], "duplicate_ast")
        self.assertIn("ineffective_output", self.requests[-1]["context"])

    def test_validator_facts_are_not_experimental_failures(self):
        rows, p = self.solve(
            [plan(), edit("return new"), edit("return x-y"), edit("return y+x")], [out(1, 4)]
        )
        self.assertEqual(len(rows), 4)
        self.assertIn("unknown_name", self.requests[2]["context"])
        self.assertEqual(len(self.runs), 1)
        self.assertIsNotNone(p)

    def test_bounded_context_preserves_all_editable_labels_with_escaped_text(self):
        from aetheros.workbench import causal_prompt as prompt
        from aetheros.history import causal_study as study
        from types import SimpleNamespace

        text = (
            "def check(x):\n"
            + "\n".join(f"    item_{n} = x + {n}  # " + "内容" * 650 for n in range(24))
            + "\n    return item_2"
        )
        parent = [dict(value=["value", False], events=[[i, "line", ""] for i in range(2, 27)])]
        ticket = SimpleNamespace(
            issue="文字" * 360, inputs=[['引号"' * 250]], expected=[["value", 0]]
        )
        src = {"A": text}
        p = agent.Profile(src, parent, ticket.expected, ticket.issue)
        self.assertEqual(len(p.ranked), 18)
        q = prompt.request("edit", p, ticket, src, dict(observations=parent), [], None)
        study.prior.long_agent.transport(study.MODEL).payload(q, study.MODEL.arm)
        for at in q["schema"]["properties"]["other"]["properties"]["at"]["enum"]:
            self.assertIn(at + " | ", q["context"])
        self.assertEqual(prompt.goal(["value", 0]), "number")
        self.assertEqual(prompt.goal(["value", False]), "false")
        self.assertNotEqual(prompt.goal(["value", []]), prompt.goal(["value", [[]]]))

    def test_plan_goal_is_checked_against_the_case_contract(self):
        plan_wrong = dict(plan(), goal="exception", invariant="definitely raise an exception")
        rows, p = self.solve([plan_wrong, edit("return x+y")], [out(1, 4)])
        self.assertEqual(rows[0]["error"], "contradicted_goal")
        self.assertEqual(rows[0]["plan"]["goal"], "number")
        self.assertNotIn("definitely raise", self.requests[1]["context"])
        self.assertIsNotNone(p)

    def test_invalid_read_cannot_evade_the_rejection_by_reformatting(self):
        rows, proposal = self.solve(
            [plan(), edit("return ghost + y"), edit("return ((ghost+y))"), edit("return x+y")],
            [out(1, 4)],
        )
        self.assertEqual(rows[1]["error"], "unknown_name")
        self.assertEqual(rows[2]["error"], "duplicate_rejection")
        self.assertIn("unknown_name", self.requests[-1]["context"])
        self.assertEqual(len(self.runs), 1)
        self.assertIsNotNone(proposal)

    def test_invalid_diagnosis_cannot_inject_a_site_or_code(self):
        rows, p = self.solve([dict(plan(), at="A:999"), edit("return y+x")], [out(1, 4)])
        self.assertEqual(rows[0]["error"], "invalid_reply")
        self.assertEqual(rows[0]["plan"]["at"], "A:2")
        self.assertNotIn("999", self.requests[1]["context"])
        self.assertIsNotNone(p)

    def test_abort_on_unconfirmed_or_mismatched_observation(self):
        rows, p = self.solve([plan(), edit("return x+y")], [out(1)])
        self.assertIsNone(p)
        self.assertFalse(rows[-1]["executed"])
        self.assertEqual(rows[-1]["status"], "inconclusive")
        self.hit["observations"] = out(1, 3)
        with self.assertRaises(EditError):
            self.solve([], [])
        with self.assertRaises(EditError):
            self.solve([], [], trace=None)
        self.assertEqual(len(self.requests), 2)

    def test_no_effect_promotes_an_untried_site_and_another_tool(self):
        self.repo, sites = fixture({"maths.py": "def add(x,y):\n    z=y\n    return x-z\n"})
        self.hit["sites"]["A"] = sites["add"]
        for obs in self.hit["observations"]:
            obs["events"] = [[2, "line", ""], [3, "line", ""], [3, "return", ""]]
        second = dict(plan("boundary", "branch"), at="A:3")
        fix = {k: dict(v, at="A:3") for k, v in edit("return x+z").items()}
        rows, p = self.solve([plan(), edit("z=y+0"), second, fix], [out(1, 2), out(1, 4)])
        self.assertEqual(rows[1]["error"], "ineffective_output")
        props = self.requests[2]["schema"]["properties"]
        self.assertEqual(props["at"]["enum"], ["A:3"])
        self.assertNotIn("data", props["tool"]["enum"])
        self.assertIsNotNone(p)

    def test_twice_ineffective_is_not_a_success_or_a_sixth_request(self):
        rows, p = self.solve(
            [plan(), edit("return x-y+0"), plan(), edit("return x-y-0"), edit("return x-y+1")],
            [out(1, 2), out(1, 2), out(2, 3)],
        )
        self.assertEqual(len(rows), 5)
        self.assertIsNone(p)
        self.assertEqual(sum(r["executed"] for r in rows), 3)
        self.assertEqual(rows[-1]["error"], "regression")
