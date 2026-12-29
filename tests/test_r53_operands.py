"""Bounded and evidence-led operand selection."""

import ast
import asyncio
import json
import unittest

from aetheros.history.ten_model import decode
from aetheros.workbench import causal_investigate as agent, causal_operands as values
from test_r53_evidence import events
from test_r53_interventions import scenario
from test_r53_investigate import blocked


def cut():
    return scenario(
        "def f(text, n):\n    return text[:n]",
        "The indicated last character should be kept.",
        [["abc", 1], ["ab", 2]],
        [events(2, outcome="a"), events(2, outcome="ab")],
        [["value", "ab"], ["value", "ab"]],
    )


class OperandTest(unittest.TestCase):
    def trial(self, raw, *, version=agent.VERSION, mode="adaptive"):
        self.programs = []
        self.requests = []

        async def ask(prompt):
            self.requests.append(prompt)
            text = json.dumps(raw)
            return (*decode(prompt, text, "stop"), dict(response=text, finish="stop"))

        def trace(code, driver, rows):
            self.programs.append(code)
            return [events(2, outcome="ab"), events(2, outcome="ab")]

        return asyncio.run(
            agent.recover(*cut(), [blocked()], ask, trace=trace, mode=mode, version=version)
        )

    def test_original_slice_and_approved_alternative(self):
        info, row, proposal = self.trial(
            dict(fix=dict(at="V1", expr="x=1"), other=dict(at="V1", expr="n+1"))
        )
        self.assertEqual([r["stage"] for r in self.requests], ["correct"])
        self.assertIn("slice upper", self.requests[0]["context"])
        self.assertIn("compile_error", self.requests[0]["context"])
        self.assertEqual(info["operands"]["V1"]["at"], "A:2")
        self.assertEqual(row["selected"], "other")
        self.assertEqual(row["status"], "public_pass")
        self.assertEqual(len(self.programs), 1)
        self.assertIn("return text[:n + 1]", self.programs[0])
        self.assertIn("return text[:n + 1]", proposal["diff"])

    def test_forbidden_or_unbound_operand_never_runs(self):
        for expr in ("n", "a#b", "n\\nreturn 2", "x := n", "lambda: n", "other", "missing(n)"):
            with self.subTest(expr=expr):
                response = dict(at="V1", expr=expr)
                _, row, proposal = self.trial(dict(fix=response, other=response))
                self.assertIsNone(proposal)
                self.assertEqual(row["status"], "rejected")
                self.assertFalse(self.programs)

    def test_previously_archived_policies_and_rules_make_no_extra_request(self):
        for version, mode in [
            (agent.INITIAL, "adaptive"),
            (agent.NUMERIC, "adaptive"),
            (agent.VERSION, "rules"),
        ]:
            _, row, patch = self.trial({}, version=version, mode=mode)
            self.assertIsNone(row)
            self.assertIsNone(patch)
            self.assertEqual(self.requests + self.programs, [])

    def test_real_class_and_independent_enumeration_exercise_same_modules(self):
        from scripts import aetheros_causal_sequence as study

        data = study.tests.panel.read(study.TARGET)
        self.assertEqual(study.fingerprint(data), study.SEAL)
        scores = study.summary(data)
        self.assertEqual(
            scores, {"ordinary": "invalid_receipt", "original": "passed", "properties": "passed"}
        )
        self.assertEqual(data["checks"]["original"]["parent"]["failed"], 1)
        self.assertEqual(data["checks"]["original"]["candidate"]["total"], 27)
        self.assertEqual(data["checks"]["properties"]["candidate"]["total"], 42)
        data["checks"]["original"]["candidate"]["source"] = "b" * 64
        with self.assertRaises(ValueError):
            study.summary(data)

    def test_reject_repeating_enclosing_predicate_as_a_single_operand(self):
        for original, replacement in [
            ("x is str", "x is not None and y is str"),
            ("x is None", "x is not None"),
            ("x + 1", "x + 1"),
        ]:
            tree = ast.parse(original, mode="eval").body
            role = "compared" if isinstance(tree, ast.Compare) else "left"
            value = values.Value("A:2", tree, tree.left, role)
            with self.subTest(source=original), self.assertRaises(ValueError):
                value.expression(ast.parse(replacement, mode="eval").body)

    def test_unicode_fstring_grouping_and_operand_labels(self):
        root = ast.parse("f'{文字*2 + 1}'", mode="eval").body
        part = next(x for x in ast.walk(root) if isinstance(x, ast.Name))
        changed = values.Value("A:2", root, part, "left").expression(
            ast.parse("a+b", mode="eval").body
        )
        self.assertIn("(a + b) * 2", changed)
        self.assertIn("文字", ast.unparse(root))
        self.assertNotIn("文字", changed)

    def test_hash_transform_requires_exception_and_exclusive_consumption(self):
        src = "def f(seq):\n    names = list(set(seq))\n    return [names.index(x) for x in seq]"
        for program, ok in [
            (src, True),
            (src.replace("return [", "return len(names), ["), False),
            (src.replace("list(set(seq))", "list(seq)"), False),
            (src.replace("f(seq)", "f(seq, set=None)"), False),
        ]:
            with self.subTest(code=program):
                args = scenario(
                    program,
                    "Avoid hashing unhashable labels",
                    [[[[1], [2]]], [[1, 2]]],
                    [events(2, (2, "TypeError"), exc="TypeError"), events(2, 3, outcome=[0, 1])],
                    [["value", [0, 1]], ["value", [0, 1]]],
                )
                repo, ticket, hit = args
                source = agent.atomic_edit.sources(repo, hit["sites"])
                profile = agent.search.Profile(
                    source, hit["observations"], ticket.expected, ticket.issue
                )
                chosen = values.sequence_options(repo, hit, ticket, profile, source)
                self.assertEqual(bool(chosen), ok)
                if ok:
                    self.assertIn("names = list(seq)", chosen[0]["proposal"]["diff"])
