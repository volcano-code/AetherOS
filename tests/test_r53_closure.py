"""Do not confuse a factory return with calls to the closure it constructs."""

import asyncio
from copy import deepcopy
import json
import unittest
from aetheros.history.ten_model import decode
from aetheros.workbench import (
    causal_closure as scope,
    causal_search as search,
    autopilot,
    atomic_edit,
)
from aetheros.workbench.edit_policy import EditError
from test_r5_edit import fixture
from test_r53_search import draft

F = """def make(get):
    cache = {}
    def take():
        key = get()
        value = cache.get(key)
        return value
    return take"""


def observed(value):
    return dict(
        events=[
            [2, "line", ""],
            [3, "line", ""],
            [7, "line", ""],
            [7, "return", ""],
            [4, "line", ""],
            [5, "line", ""],
            [6, "line", ""],
            [6, "return", ""],
        ],
        value=["value", value],
    )


class Closure(unittest.TestCase):
    def setUp(self):
        self.repo, refs = fixture({"app.py": F + "\n"})
        self.sites = {"A": refs["make"]}
        self.sources = atomic_edit.sources(self.repo, self.sites)
        self.events = [observed(3), observed(2)]
        self.ticket = autopilot.Ticket(
            "Return key instead of cached value",
            [[None], [2]],
            [["value", None], ["value", 2]],
            [r["value"] for r in self.events],
        )
        self.project = scope.focus(self.sources, self.events)

    def test_first_failing_inner_invocation_is_separate_and_line_numbers_are_local(self):
        chain = deepcopy(self.events)
        seq = chain[0]["events"]
        seq.extend(
            [[4, "line", ""], [5, "line", ""], [5, "exception", "TypeError"], [5, "return", ""]]
        )
        view = scope.focus(self.sources, chain)
        self.assertEqual(view.offset, 2)
        self.assertEqual(view.name, "take")
        self.assertEqual(view.calls, [1, 0])
        self.assertEqual(
            view.observations[0]["events"],
            [[2, "line", ""], [3, "line", ""], [3, "exception", "TypeError"], [3, "return", ""]],
        )
        self.assertEqual(chain[0]["events"][0], [2, "line", ""])

    def test_ambiguous_projections_are_declined(self):
        for text in [
            F.replace("return take", "return take()"),
            F.replace("take():", "take():\n        nonlocal cache"),
            F.replace("key = get()", "key = take()"),
            F.replace("def take():", "@decorate\n    def take():"),
        ]:
            self.assertIsNone(scope.focus({"A": text}, self.events))
        self.assertIsNone(scope.focus(dict(A=F, B=F), self.events))
        for events in [
            self.events[0]["events"][:4],
            self.events[0]["events"][:-1],
            self.events[0]["events"] + [[2, "return", ""]],
        ]:
            self.assertIsNone(scope.focus(self.sources, [dict(events=events, value=["value", 1])]))

    def test_changed_inner_expression_uses_original_coordinates_and_validates_whole_module(self):
        info = search.Profile(
            self.project.sources, self.project.observations, self.ticket.expected, self.ticket.issue
        )
        sol = self.project.compile_change(
            self.repo, self.sites, self.project.sources, info, "A:4", "key"
        )
        self.assertEqual(sol["code"]["A"], F.replace("return value", "return key"))
        self.assertIn("inner_edit", sol)
        self.assertEqual(
            atomic_edit.from_diff(self.repo, self.sites, sol["diff"]),
            (sol["code"], sol["modules"], sol["diff"]),
        )
        for bad in ("unknown", "1; pass", "get()", "key\nother = 0"):
            with self.subTest(bad=bad), self.assertRaises(EditError):
                self.project.compile_change(
                    self.repo, self.sites, self.project.sources, info, "A:4", bad
                )

    def test_model_sees_local_producer_but_runner_gets_complete_factory(self):
        prompts, code = [], []

        async def ask(p):
            prompts.append(p)
            raw = json.dumps(draft("key", at="A:4"))
            return (*decode(p, raw, "stop"), dict(response=raw, finish="stop"))

        def run(program, driver, inputs):
            code.append(program)
            return [observed(None), observed(2)]

        rows, p = asyncio.run(
            search.solve(
                self.repo,
                self.ticket,
                dict(sites=self.sites, observations=self.events),
                ask,
                trace=run,
            )
        )
        self.assertIn("take", prompts[0]["context"])
        self.assertIn("def make", code[0])
        self.assertIn("return key", p["code"]["A"])
        self.assertEqual(rows[0]["evidence"]["closure"]["offset"], 2)

    def test_missing_value_guard_requires_a_contrast(self):
        info = search.Profile(
            self.project.sources, self.project.observations, self.ticket.expected, self.ticket.issue
        )
        args = self.repo, self.sites, info
        (guard,) = self.project.catalog(*args, self.ticket)
        self.assertIn("if key is None:", guard.proposal["code"]["A"])
        t = deepcopy(self.ticket)
        t.inputs[1][0] = None
        self.assertEqual(self.project.catalog(*args, t), [])
