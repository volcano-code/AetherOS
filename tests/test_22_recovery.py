"""Exercise the live repair loop with deterministic backend responses."""

import asyncio
from dataclasses import replace
import json
from unittest import TestCase

import test_nineteen_policy as prior
import test_sixteen as fixtures
from test_twenty_edit import fixture, select
from test_22_feedback import sample

from aetheros.history import eighteen, nineteen
from aetheros.ledger import canonical_json
from aetheros.workbench import auto_jobs, expression_edit, repair_feedback, guided_agent

BAD = {"expression": "extra - current"}
GOOD = {"expression": "current + extra"}


def run(replies, solver=None):
    from aetheros.workbench import recovery_agent as agent

    repo = fixtures.snapshot(prior.STOCK)
    ticket = auto_jobs.ticket("add_units", json.dumps(prior.QUANTITY))
    with prior.offline(replies) as prompts:
        data, changes = asyncio.run(
            nineteen.evaluate(repo, ticket, eighteen.MODEL, solver=solver or agent)
        )
    return data["arms"]["agent"], changes["agent"], prompts


class FeedbackPolicy(TestCase):
    def test_identical_static_response_has_no_third_edit(self):
        bad = dict(expression="missing_name")
        audit, _, sent = run([prior.DIAG, bad, bad])
        self.assertEqual(len(sent), 3)
        self.assertTrue(audit["rejected"][-1]["repeated"])
        self.assertEqual(audit["decision"]["counts"]["model_executions"], 0)

    def test_control_stays_identical_before_a_failure(self):
        a, x, p = run([prior.DIAG, GOOD])
        b, y, q = run([prior.DIAG, GOOD], guided_agent)
        self.assertEqual(p, q)
        self.assertEqual(x, y)
        self.assertEqual(a["decision"]["patch"], b["decision"]["patch"])
        self.assertEqual(a["correction"]["outcome"], "first_pass")
        self.assertEqual(a["correction"]["records"][0]["broken"], [])

    def test_execution_feedback_is_bound_and_persists_through_a_duplicate(self):
        a, x, p = run([prior.DIAG, BAD, {"expression": "(extra-current)"}, GOOD])
        self.assertEqual(a["decision"]["counts"]["model_executions"], 2)
        self.assertEqual(a["decision"]["origin"], "model")
        self.assertEqual(a["correction"]["outcome"], "corrected_public")
        self.assertEqual(a["rejected"][1]["error"], "duplicate_ast")
        steps = a["correction"]["records"]
        self.assertEqual([r["round"] for r in steps], [1, 3])
        self.assertEqual(steps[0]["patch"], a["attempts"][0]["patch"])
        self.assertEqual(steps[1]["uses"], steps[0]["receipt"])
        self.assertEqual(steps[1]["broken"], [])
        self.assertTrue(x)
        for spec in p[2:]:
            for word in ("line 2", "extra - current", "expected", "passing", "regressed"):
                self.assertIn(word, spec["context"])
        self.assertIn("duplicate_ast", p[3]["context"])

    def test_static_rejection_and_rule_fallback_are_separate(self):
        a, x, p = run([prior.DIAG, {"expression": "x_unknown"}, GOOD])
        self.assertEqual(a["correction"]["outcome"], "first_pass")
        self.assertEqual(a["correction"]["records"][0]["uses"], None)
        a, x, p = run([prior.DIAG, BAD, None, BAD])
        self.assertEqual(a["decision"]["origin"], "grammar")
        self.assertEqual(a["correction"]["outcome"], "rules_public")
        self.assertEqual(a["decision"]["counts"]["model_executions"], 1)
        self.assertLessEqual(a["runs"], 6)

    def test_native_feedback_must_exclude_the_failed_candidate(self):
        from aetheros.workbench import recovery_agent as agent

        first, _, _ = run([prior.DIAG, GOOD])
        facts = dict(
            patch=first["decision"]["patch"],
            receipt="b" * 64,
            failed=1,
            total=6,
            tests=["tests/test_a.py::test_sum"],
        )
        policy = agent.Policy(facts)
        a, x, p = run([prior.DIAG, GOOD, None, None], policy)
        self.assertIn("test_sum", p[1]["context"])
        self.assertEqual(a["rejected"][0]["error"], "previously_failed")
        self.assertEqual(a["decision"]["counts"]["model_executions"], 0)
        self.assertNotEqual(a["decision"]["patch"], facts["patch"])
        self.assertIsNone(x)

    def test_budget_and_no_hidden_channel(self):
        from aetheros.workbench import recovery_prompt as prompts

        src = "def repair(x):\n    if x is not None and 3 <= x < 42:\n        return 1\n    return 0\n"
        repo, sites = fixture(src)
        table = expression_edit.catalog(repo, sites)
        key = select(table, "condition", "x is not None and 3 <= x < 42")
        facts = sample()
        ticket = replace(
            facts["ticket"],
            issue="Widen the range from 3 onward. " + "笔" * 2200,
            adapter="NEVER_PRINT_PRIVATE_DRIVER",
        )
        record = repair_feedback.capture(**facts)
        spec = prompts.build(
            repo,
            ticket,
            dict(sites=sites, observations=facts["before"]),
            table,
            [key],
            [],
            "inspect_branch",
            record,
            None,
        )
        msg = [
            dict(role=k, content=spec[key])
            for k, key in (("system", "system"), ("user", "context"))
        ]
        self.assertLessEqual(len(canonical_json(msg).encode()), 7500)
        self.assertIn("TypeError", spec["context"])
        self.assertNotIn("NEVER_PRINT_PRIVATE_DRIVER", str(spec))
        self.assertIn("bound", spec["context"])

    def test_narrowing_only_changes_one_previously_executed_string(self):
        from aetheros.workbench import recovery_prompt as p

        text = r"'' if re.fullmatch(r'[a-z]{2}\.[A-Z]{2}', val) else val"
        record = dict(
            edits=[dict(at="A8", new=text)],
            repaired=[0],
            regressed=[],
            cases=[dict(exception=None)],
        )
        self.assertEqual(p.single_pattern(record, ["A8"]), r"[a-z]{2}\.[A-Z]{2}")
        self.assertIsNone(p.single_pattern(record, ["A5"]))
        self.assertIsNone(p.single_pattern(dict(record, regressed=[1]), ["A8"]))
        self.assertIsNone(p.single_pattern(dict(record, repaired=[]), ["A8"]))
        self.assertIsNone(
            p.single_pattern(dict(record, edits=[dict(at="A8", new="re.match(a,b)")]), ["A8"])
        )
        spec = dict(schema=dict(properties=dict(pattern={})))
        import ast

        for value in (r"[a-z]{2,}\.[A-Z]{2}", "') + call() + ('"):
            edit = p.translate(spec, dict(pattern=value), ["A8"], record)[0]
            self.assertEqual(edit["at"], "A8")
            root = ast.parse(edit["new"], mode="eval")
            self.assertEqual(len([n for n in ast.walk(root) if isinstance(n, ast.Call)]), 1)
            self.assertEqual(root.body.test.args[0].value, value)
        with self.assertRaises(ValueError):
            p.translate(spec, dict(pattern="..."), ["B1"], record)
