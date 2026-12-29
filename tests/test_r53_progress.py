"""An unchanged external error may now occur at a different statement."""

import asyncio
import json
from unittest import TestCase

from aetheros.history.ten_model import decode
from aetheros.workbench import autopilot, causal_search as search
from test_r53_evidence import events
from test_r5_edit import fixture
from test_r53_search import draft


def error(*path):
    row = events(*path, (path[-1], "ZeroDivisionError"), exc="ZeroDivisionError")
    row["frames"] = [[path[-1], {}]]
    return row


class Progress(TestCase):
    def setUp(self):
        self.src = "def ratio(a,b):\n    n=6//a\n    k=4//b\n    return n+k\n"
        self.repo, refs = fixture({"ratios.py": self.src})
        self.parent = [error(2), events(2, 3, 4, outcome=5)]
        self.hit = dict(sites={"A": refs["ratio"]}, observations=self.parent)
        self.t = autopilot.Ticket(
            "Use divisor 1 for zero inputs",
            [[0, 0], [2, 2]],
            [["value", 10], ["value", 5]],
            [x["value"] for x in self.parent],
        )
        self.prompts = []
        self.programs = []

    def invoke(self, first=None, *, incomplete=False):
        replies = iter([draft("6 // (a or 1)"), draft("4 // (b or 1)", at="A:3"), draft("a")])
        probes = iter(
            [
                first or [error(2, 3), self.parent[1]],
                None if incomplete else [events(2, 3, 4, outcome=10), self.parent[1]],
                [events(2, 3, 4, outcome=0), self.parent[1]],
            ]
        )

        async def ask(q):
            self.prompts.append(q)
            raw = json.dumps(next(replies))
            return (*decode(q, raw, "stop"), dict(response=raw, finish="stop"))

        def run(text, d, inputs):
            self.programs.append(text)
            return next(probes)

        return asyncio.run(search.solve(self.repo, self.t, self.hit, ask, trace=run))

    def test_keep_one_change_only_after_a_verified_move(self):
        rows, p = self.invoke()
        self.assertEqual(rows[0]["error"], "ineffective_output")
        self.assertEqual(rows[0]["movement"]["to"], "A:3")
        self.assertEqual(rows[1]["continued"], rows[0]["patch"])
        self.assertIn("moved", self.prompts[1]["context"])
        self.assertEqual(
            self.prompts[1]["schema"]["properties"]["fix"]["properties"]["at"]["enum"], ["A:3"]
        )
        self.assertEqual(len(p["edits"]), 2)
        self.assertIn("(a or 1)", self.programs[1])
        self.assertIn("(b or 1)", self.programs[1])
        self.assertEqual(rows[1]["status"], "public_pass")

    def test_cannot_continue_from_a_regression_or_the_same_site(self):
        for first in [self.parent, [error(2, 3), error(2)]]:
            self.prompts.clear()
            rows, _ = self.invoke(first)
            self.assertNotIn("movement", rows[0])
            self.assertFalse(any("continued" in r for r in rows))

    def test_failed_combined_execution_returns_no_patch(self):
        rows, p = self.invoke(incomplete=True)
        self.assertIsNone(p)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[-1]["status"], "inconclusive")
