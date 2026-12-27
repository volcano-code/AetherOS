"""Ground edit instructions in the selected parent expression. No new grading or execution path."""

import asyncio
from dataclasses import replace
import json
from unittest import TestCase

import test_nineteen_policy as prior
import test_sixteen as examples
from test_twenty_compact import CODEC, RECORD
from test_twenty_edit import fixture, select, FORWARD

from aetheros.history import eighteen, nineteen
from aetheros.ledger import canonical_json
from aetheros.workbench import auto_jobs, compact_agent, expression_edit, guided_agent
from aetheros.workbench.autopilot import Ticket


def spec(text, role, expr, *, history=(), issue="repair this", dep=None):
    repo, sites = fixture(text)
    if dep:
        repo = replace(repo, files={**repo.files, "vocab.py": dep.encode()})
    table = expression_edit.catalog(repo, sites)
    key = select(table, role, expr)
    ticket = Ticket(issue, [], [], [], "PRIVATE_DRIVER")
    return guided_agent.build(
        repo, ticket, dict(sites=sites), table, [key], history, "inspect_branch"
    )


def solve(replies, files=prior.STOCK, issue="add_units", rows=prior.QUANTITY):
    repo = examples.snapshot(files)
    ticket = auto_jobs.ticket(issue, json.dumps(rows))
    with prior.offline(replies) as prompts:
        data, changes = asyncio.run(
            nineteen.evaluate(repo, ticket, eighteen.MODEL, solver=guided_agent)
        )
    return data, changes["agent"], prompts


class Grounding(TestCase):
    def test_constant_leaf_is_a_hint_not_an_answer_list(self):
        src = 'import re\ndef repair(x):\n    if re.match("abc", x): return x\n    return "ok"\n'
        p = spec(src, "return", '"ok"')
        self.assertIn("scalar literal", p["context"])
        self.assertNotIn("fullmatch", p["context"])
        self.assertNotIn("PRIVATE_DRIVER", p["context"])
        self.assertEqual(p["schema"]["properties"]["expression"], {"type": "string"})

    def test_chained_comparison_is_factored_for_explanation_only(self):
        expr = "rate is not None and 3 <= rate < 45"
        src = f"def repair(rate):\n    if {expr}: return 1\n    return 2\n"
        p = spec(src, "condition", expr)
        self.assertIn("rate < 45", p["context"])
        self.assertIn("3 <= rate", p["context"])
        self.assertIn("rate is not None", p["context"])
        self.assertIn("separate constraints", p["context"])
        self.assertNotIn(
            "separate constraints",
            spec(
                src.replace("3 <= rate < 45", "rate > 2"),
                "condition",
                "rate is not None and rate > 2",
            )["context"],
        )

    def test_mapping_and_instance_facts_are_scoped(self):
        expr = 'opts.get("rate", 4)'
        p = spec('def repair(opts):\n    return {"result": ' + expr + "}\n", "dict_value", expr)
        self.assertIn("isinstance", p["context"])
        self.assertIn("falsy", p["context"])
        p = spec(RECORD, "element", "book.encode(w)", dep=CODEC)
        self.assertIn("book.encoder", p["context"])
        self.assertIn("K0", p["context"])
        self.assertNotIn("book.encoder", spec(RECORD, "element", "book.encode(w)")["context"])
        self.assertNotIn("book.encoder[K0]", p["context"])

    def test_no_expansion_of_keyword_permissions(self):
        src = FORWARD.replace("value, *, low=None, high=None", "value")
        p = spec(src, "keywords", "invoke(value)")
        self.assertIn("Unfilled keyword names: none", p["context"])
        self.assertIn("signature", p["context"])

    def test_latest_error_survives_escaping_and_multi_byte_limit(self):
        expr = "item + units"
        text = f"def repair(item, units):\n    return {expr}\n"
        history = [
            dict(error="compile_error", hint="bad" + '"\\' * 2000, proposal=["NEVER_ECHO"])
        ] * 2
        p = spec(text, "return", expr, history=history, issue=('📦"\\') * 1000)
        self.assertIn(expr, p["context"])
        self.assertIn("compile_error", p["context"])
        self.assertNotIn("NEVER_ECHO", p["context"])
        self.assertEqual(p["stage"], "correct")
        self.assertLessEqual(
            len(
                canonical_json(
                    [
                        dict(role="system", content=p["system"]),
                        dict(role="user", content=p["context"]),
                    ]
                ).encode()
            ),
            7500,
        )

    def test_rejected_code_is_not_reinserted_but_result_and_reason_are_retained(self):
        data, changes, prompts = solve(
            [
                prior.DIAG,
                dict(expression="extra + missing(19)"),
                dict(expression="current * extra"),
                dict(expression="current + extra"),
            ]
        )
        a = data["arms"]["agent"]
        self.assertIn("current + extra", changes["A"])
        self.assertNotIn("missing(19)", prompts[2]["context"])
        self.assertIn(a["rejected"][0]["error"], prompts[2]["context"])
        self.assertIn("wrong_result", prompts[3]["context"])
        self.assertIn("instead of", prompts[3]["context"])
        self.assertEqual(a["decision"]["policy"], "R4-20.2")
        self.assertEqual(a["runs"], 2)
        self.assertEqual(len(a["focus"]), 3)
        self.assertEqual(a["decision"]["counts"]["edits"], 3)
        self.assertEqual(compact_agent.VERSION, "R4-20.1")
        self.assertIsNot(compact_agent.solve, guided_agent.solve)
        for k in ("rules", "pure"):
            self.assertEqual(data["arms"][k]["decision"]["policy"], "R4-19")

    def test_no_edits_without_localization_and_no_change_to_both_file_protocol(self):
        data, changes, prompts = solve([], issue="abczzz")
        self.assertEqual(prompts, [])
        self.assertIsNone(changes)
        self.assertEqual(data["arms"]["agent"]["status"], "not_located")
        data, changes, prompts = solve(
            [prior.DIAG, dict(expression="amount + cost(amount)", second="amount * 3")],
            examples.FILES,
            "invoice amount",
            prior.INVOICE,
        )
        self.assertEqual(set(changes), {"A", "B"})
        self.assertEqual(set(prompts[-1]["schema"]["properties"]), {"expression", "second"})
        self.assertTrue(data["arms"]["agent"]["decision"]["alias_grounded"])
