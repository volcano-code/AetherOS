"""Only after scoring. Distinguish representability from retrieval or model accuracy."""

import ast
from unittest import TestCase


class Diagnosis(TestCase):
    def test_joint_replacement_and_renamed_anchor(self):
        from aetheros.history.editor_diagnosis import align, token

        old = ast.parse("def f(x):\n    return x*2 + 3")
        new = ast.parse("def f(x):\n    return x*4 + 9")
        expr = old.body[0].body[0].value
        slots = {token(expr): "A1", token(expr.left.right): "A2", token(expr.right): "A3"}
        options = align(old, new, slots)
        self.assertIn((("A1", "x * 4 + 9"),), options)
        self.assertIn((("A2", "4"), ("A3", "9")), options)
        slots.pop(token(expr))
        self.assertFalse(align(old, new, slots, 1))
        self.assertTrue(align(old, new, slots, 2))
        self.assertFalse(align(old, ast.parse("def f(x,y):\n    return x*2 + 9"), slots))

    def test_statement_insertion_not_an_expression_replacement(self):
        from aetheros.history.editor_diagnosis import align, token

        old = ast.parse("def f(x):\n    return x")
        slots = {token(old.body[0].body[0].value): "A1"}
        self.assertFalse(align(old, ast.parse("def f(x):\n    x=1\n    return x"), slots))

    def test_reject_stale_report_and_omission(self):
        from aetheros.history.editor_diagnosis import aggregate
        from aetheros.history import blind_score

        *_, answer = blind_score.open_seal()
        report = blind_score.read(blind_score.EV / "report.json")
        with self.assertRaises(ValueError):
            aggregate(answer, report, {})
