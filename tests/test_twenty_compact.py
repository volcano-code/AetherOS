"""Compact protocol. Host selection is public-only and all proposed changes keep the original guard."""

import asyncio
from dataclasses import replace
import json
from unittest import TestCase

import test_nineteen_policy as prior
import test_sixteen as examples
from test_twenty_edit import fixture, select, GUARD, FORWARD

from aetheros.history import eighteen, nineteen
from aetheros.workbench import auto_jobs, compact_agent, compact_edit, expression_edit


RECORD = "from vocab import Codec as V\nbook = V()\ndef repair(words):\n    return [book.encode(w) for w in words]\n"
CODEC = """class Codec:
    def __init__(self):
        self.encoder = {"<first>": 0, "<last>": 1}

    def encode(self, text, *, strip=False):
        return [ord(letter) for letter in text]
"""


class Unwrap(TestCase):
    def test_only_one_return_or_condition_header_may_be_projected(self):
        table = expression_edit.catalog(*fixture(GUARD))
        cond = table[select(table, "condition", "version and version < (16,)")]
        result = table[select(table, "return", "True")]
        for s, raw, expected in [
            (result, "return None", "None"),
            (result, "return version, None", "(version, None)"),
            (result, "not version", "not version"),
            (result, "'return wrapped'", "'return wrapped'"),
            (cond, "if version is not None:", "version is not None"),
        ]:
            self.assertEqual(compact_edit.expression(s, raw), expected)
        for s, raw in [
            (cond, "if version: return None"),
            (cond, "return True"),
            (result, "if True:"),
            (result, "return x; log(x)"),
            (result, "return x # suffix"),
            (result, "return"),
            (result, "return (x := y)"),
            (result, "return 1\nreturn 2"),
        ]:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                expression_edit.replacement(s, compact_edit.expression(s, raw))

    def test_only_exact_assignment_target_can_be_elided(self):
        table = expression_edit.catalog(*fixture(FORWARD))
        s = table[select(table, "value", "None if low else high")]
        self.assertEqual(compact_edit.expression(s, "upper = high"), "high")
        for bad in [
            "low = high",
            "upper = low = high",
            "upper += high",
            "upper = high; log()",
            "upper = high # no",
            "upper = high\nbad = 4",
        ]:
            with self.assertRaises(ValueError):
                expression_edit.replacement(s, compact_edit.expression(s, bad))

    def test_reject_an_unsupported_keyword_on_a_statically_resolved_imported_method(self):
        base, sites = fixture(RECORD)
        repo = replace(base, files={**base.files, "vocab.py": CODEC.encode()})
        table = expression_edit.catalog(repo, sites)
        key = select(table, "element", "book.encode(w)")
        self.assertIn("book.encode", compact_edit.methods(repo, table[key]))

        def program(expr):
            return expression_edit.bind(table, [dict(at=key, new=expr)])

        old = program("book.encode(w, special=True)")
        self.assertTrue(expression_edit.apply(repo, sites, old))
        for raw in ("book.encode(w, special=True)", "book.encode(w, w)", "book.encode()"):
            with self.assertRaisesRegex(ValueError, "signature_mismatch"):
                compact_edit.apply(repo, sites, program(raw))
        approved = program("[book.encoder[K0]] + book.encode(w, strip=True)")
        changes, _, _ = compact_edit.apply(repo, sites, approved)
        self.assertIn("book.encoder['<first>']", changes["A"])
        stale = replace(
            repo, files={**repo.files, "vocab.py": CODEC.replace("strip", "extra").encode()}
        )
        with self.assertRaisesRegex(ValueError, "stale_anchor"):
            compact_edit.apply(stale, sites, approved)

    def test_ambiguous_methods_and_decorated_bindings_do_not_authorize_new_keywords(self):
        for codec, src in [
            (CODEC.replace("    def encode", "    @wrapper\n    def encode"), RECORD),
            (CODEC + "\n    def encode(self, s, **extra): pass\n", RECORD),
            (CODEC, RECORD.replace("def repair(words)", "def repair(words,book)")),
            (CODEC, RECORD.replace("book = V()", "book = V()\nbook = fake")),
            (CODEC + "\nclass Codec: pass\n", RECORD),
            (CODEC + "\nCodec = another\n", RECORD),
            (CODEC + "\nCodec.encode = other_method\n", RECORD),
            (CODEC, RECORD.replace("book = V()", "book = V()\nV.encode = other_method")),
            (CODEC.replace("class Codec:", "class Codec:\n    def __new__(cls): pass"), RECORD),
        ]:
            base, sites = fixture(src)
            repo = replace(base, files={**base.files, "vocab.py": codec.encode()})
            table = expression_edit.catalog(repo, sites)
            k = select(table, "element", "book.encode(w)")
            self.assertFalse(compact_edit.methods(repo, table[k]))
            with self.assertRaisesRegex(ValueError, "signature_mismatch"):
                compact_edit.apply(
                    repo,
                    sites,
                    expression_edit.bind(table, [dict(at=k, new="book.encode(w, special=True)")]),
                )


def evaluate(replies, files=prior.STOCK, issue="add_units", rows=prior.QUANTITY):
    repo = examples.snapshot(files)
    ticket = auto_jobs.ticket(issue, json.dumps(rows))
    with prior.offline(replies) as prompts:
        batch, changes = asyncio.run(
            nineteen.evaluate(repo, ticket, eighteen.MODEL, solver=compact_agent)
        )
    return batch["arms"]["agent"], changes["agent"], prompts


class Compact(TestCase):
    def test_no_return_scaffold_echo_and_model_still_supplies_the_whole_expression(self):
        audit, changes, prompts = evaluate([prior.DIAG, dict(expression="return current + extra")])
        self.assertNotIn("return return |", prompts[1]["context"])
        self.assertNotIn("current + extra", prompts[1]["context"])
        self.assertIn("current - extra", prompts[1]["context"])
        self.assertEqual(set(prompts[1]["schema"]["properties"]), {"expression"})
        self.assertEqual(audit["decision"]["policy"], "R4-20.1")
        self.assertEqual(audit["decision"]["counts"]["model_executions"], 1)
        self.assertEqual(audit["attempts"][0]["edits"][0]["new"], "current + extra")
        self.assertIn("return current + extra", changes["A"])

    def test_repeated_bad_result_and_unknown_name_change_the_next_message(self):
        audit, changes, prompts = evaluate(
            [
                prior.DIAG,
                dict(expression="missing"),
                dict(expression="extra - current"),
                dict(expression="current + extra"),
            ]
        )
        self.assertTrue(changes)
        self.assertIn("unknown_name", prompts[2]["context"])
        self.assertIn("missing", prompts[2]["context"])
        self.assertIn("wrong_result", prompts[3]["context"])
        self.assertIn("extra - current", prompts[3]["context"])
        self.assertEqual(audit["decision"]["counts"]["edits"], 3)
        self.assertEqual(audit["runs"], 2)

    def test_linked_edits_still_require_both_source_proofs(self):
        result, changes, prompts = evaluate(
            [prior.DIAG, dict(expression="amount + cost(amount)", second="amount * 3")],
            examples.FILES,
            "invoice amount",
            prior.INVOICE,
        )
        self.assertEqual(result["decision"]["status"], "public_pass")
        self.assertIn("cost", prompts[1]["context"])
        self.assertEqual(set(changes), {"A", "B"})
        self.assertEqual(len(result["attempts"][0]["edits"]), 2)

    def test_grammar_control_no_samples_and_no_target_keep_old_behavior(self):
        fallback, _, _ = evaluate([prior.DIAG, None, None, None])
        self.assertEqual(fallback["decision"]["origin"], "grammar")
        self.assertEqual(fallback["decision"]["counts"]["model_executions"], 0)
        audit, _, _ = evaluate([prior.DIAG, dict(expression="current + extra")], rows=[])
        self.assertEqual((audit["runs"], audit["status"]), (0, "unverified"))
        miss, _, prompts = evaluate([], issue="xyzabc")
        self.assertEqual((miss["status"], prompts), ("not_located", []))


class Presentation(TestCase):
    def test_keyword_blank_shows_the_preserved_call_and_only_unfilled_names(self):
        for src, blank, names in [
            (FORWARD, "invoke(value, ___)", "low, high"),
            (
                FORWARD.replace("return invoke(value)", "return invoke(value, low=low,)"),
                "invoke(value, low=low, ___)",
                "high",
            ),
            (
                FORWARD.replace("value, *, low=None, high=None", "value"),
                "invoke(value, ___)",
                "none",
            ),
        ]:
            repo, sites = fixture(src)
            table = expression_edit.catalog(repo, sites)
            site = next(v for v in table.values() if v.role == "keywords")
            text = compact_agent.describe(repo, sites["A"], site, "expression")
            self.assertIn(blank, text)
            self.assertIn("Unfilled keyword names: " + names + "\n", text)

    def test_context_never_reads_the_next_definition_and_limits_payload(self):
        from aetheros.workbench.autopilot import Ticket
        from aetheros.ledger import canonical_json

        repo, sites = fixture("def repair(x):\n    if x: return True\nprivate_marker = 1\n")
        table = expression_edit.catalog(repo, sites)
        key = select(table, "condition", "x")
        ticket = Ticket("🔹" * 280, [], [], [], "PRIVATE_ADAPTER")
        spec = compact_agent.build(
            repo, ticket, dict(sites=sites), table, [key], [], "inspect_branch"
        )
        self.assertNotIn("private_marker", spec["context"])
        self.assertNotIn("PRIVATE_ADAPTER", spec["context"])
        crazy = Ticket(
            "x" * 1100, [["\\" * 270]] * 3, [["value", "\\" * 500]] * 3, [], "PRIVATE_ADAPTER"
        )
        history = [dict(proposal=["\\" * 600], error="wrong_result", hint="\\" * 390)] * 2
        hit = dict(sites=sites, observations=[dict(value=["value", '"' * 500])] * 3)
        spec = compact_agent.build(repo, crazy, hit, table, [key], history, "inspect_branch")
        self.assertLessEqual(
            len(
                canonical_json(
                    [
                        dict(role="system", content=spec["system"]),
                        dict(role="user", content=spec["context"]),
                    ]
                ).encode()
            ),
            7500,
        )
        self.assertIn("Original expression", spec["context"])

    def test_rejected_method_signature_corrects_against_parent_without_consuming_execution(self):
        from aetheros.workbench.autopilot import Ticket

        base, sites = fixture(RECORD)
        repo = replace(base, files={**base.files, "vocab.py": CODEC.encode()})
        ticket = Ticket("fix encoding", [[1]], [["value", [5]]], [["value", [4]]])
        hit = dict(sites=sites, observations=[dict(value=["value", [4]], events=[[2, "line", ""]])])
        location = dict(probes=[hit], choice=0)
        prompts = []
        calls = []
        replies = [
            prior.DIAG,
            dict(expression="book.encode(w, bogus=True)"),
            dict(expression="[book.encoder[K0]] + book.encode(w)"),
        ]

        async def answer(prompt):
            prompts.append(prompt)
            return replies[len(prompts) - 1], None, {}

        def trace(text, driver, rows):
            calls.append(text)
            return [dict(value=["value", [5]], events=[[2, "line", ""]])]

        audit, _ = asyncio.run(
            compact_agent.solve(repo, ticket, location, answer, trace, lambda *_: [])
        )
        self.assertEqual(audit["status"], "public_pass")
        self.assertEqual(audit["runs"], 1)
        self.assertEqual(len(calls), 1)
        self.assertNotIn("bogus", calls[0])
        self.assertIn("signature_mismatch", prompts[2]["context"])
        self.assertIn("book.encode(text", prompts[2]["context"])

    def test_duplicate_public_patch_is_not_run_twice(self):
        audit, _, prompts = evaluate(
            [
                prior.DIAG,
                dict(expression="extra - current"),
                dict(expression="(extra - current)"),
                dict(expression="current + extra"),
            ]
        )
        self.assertEqual(audit["runs"], 2)
        self.assertEqual(audit["decision"]["errors"], ["wrong_result", "duplicate_ast"])
        self.assertIn("duplicate_ast", prompts[-1]["context"])

    def test_signature_and_pure_controls_are_unchanged_in_old_pair(self):
        from test_twenty_agent import run

        old, _, _, base_prompts = run(
            [prior.DIAG, dict(edits=[dict(at="A1", new="current + extra")])]
        )
        repo = examples.snapshot(prior.STOCK)
        ticket = auto_jobs.ticket("add_units", json.dumps(prior.QUANTITY))
        with prior.offline([prior.DIAG, dict(expression="current + extra")]) as prompts:
            audit, _ = asyncio.run(
                nineteen.evaluate(repo, ticket, eighteen.MODEL, solver=compact_agent)
            )
        self.assertEqual(base_prompts[0], prompts[0])
        self.assertEqual(old, audit["location"])
        self.assertFalse(any(audit["arms"][a]["turns"] for a in ("pure", "rules")))
