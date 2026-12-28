"""Exercise the model proposal boundary with an instrumented local transport."""

import asyncio
import json
from unittest import TestCase

from aetheros.history import eighteen, ten_model
from aetheros.workbench import atomic_agent as agent, autopilot, long_agent
from test_r5_edit import fixture, edit


class ModelEdits(TestCase):
    def setUp(self):
        self.repo, refs = fixture()
        self.hit = dict(sites={"A": refs["adjust"]})
        self.ticket = autopilot.Ticket("correct addition", [[3]], [["value", 4]], [["value", 2]])
        self.calls = []
        self.programs = []

    async def ask(self, prompt):
        self.calls.append(prompt)
        raw = self.replies.pop(0)
        client = long_agent.transport(eighteen.MODEL)
        client.payload(prompt, eighteen.MODEL.arm)
        answer, error = ten_model.decode(prompt, json.dumps(dict(edits=raw)), "stop")
        return answer, error, dict(response="synthetic", elapsed_ms=1)

    def trace(self, text, driver, rows):
        self.programs.append(text)
        return [dict(value=["value", 4 if "+ 1" in text else 5], events=[])]

    def test_static_and_public_feedback_have_distinct_receipts(self):
        self.replies = [
            [edit("A:2", "return missing")],
            [edit("A:2", "return y + 2")],
            [edit("A:2", "return y + 1")],
        ]
        records, proposal = asyncio.run(
            agent.solve(self.repo, self.ticket, self.hit, self.ask, trace=self.trace)
        )
        self.assertEqual(len(records), 3)
        self.assertEqual([r["executed"] for r in records], [False, True, True])
        self.assertEqual(records[-1]["status"], "public_pass")
        self.assertIn("unknown_name", self.calls[1]["context"])
        self.assertIn("observed", self.calls[2]["context"])
        self.assertIn("return y + 1", proposal["code"]["A"])

    def test_native_waits_for_approval_and_no_hidden_information(self):
        self.replies = [[edit("A:2", "return y + 1")]]
        details = dict(
            failed=1,
            total=24,
            tests=["tests/test_total.py::test_add"],
            changes=["+return y + 2"],
            private="not_visible",
        )
        rows, item = asyncio.run(
            agent.solve(self.repo, self.ticket, self.hit, self.ask, feedback=details)
        )
        self.assertEqual(rows[-1]["status"], "review")
        self.assertFalse(rows[-1]["executed"])
        self.assertIn("test_add", self.calls[0]["context"])
        self.assertNotIn("not_visible", json.dumps(self.calls))
        self.assertEqual(item["edits"][0]["at"], "A:2")

    def test_duplicate_does_not_run_twice_and_late_syntax_errors_keep_denominator(self):
        wrong = [edit("A:2", "return y + 2")]
        self.replies = [wrong, wrong, [edit("A:2", "return (")]]
        rows, item = asyncio.run(
            agent.solve(self.repo, self.ticket, self.hit, self.ask, trace=self.trace)
        )
        self.assertIsNone(item)
        self.assertEqual(len(self.programs), 1)
        self.assertEqual(
            [r["error"] for r in rows], ["wrong_result", "duplicate_ast", "compile_error"]
        )
