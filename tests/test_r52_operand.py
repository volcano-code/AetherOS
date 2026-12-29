import unittest
from aetheros.workbench import atomic_edit, reliable_edit as edit
from aetheros.workbench.reliable_operand import operands
from test_r5_edit import fixture


class Operand(unittest.TestCase):
    def setUp(self):
        self.repo, refs = fixture(
            {
                "calc.py": """def f(值, step):
    factor = step + 1
    if 值 > step:
        return 值 - step * factor
    return 值 + 值
"""
            }
        )
        self.sites = {"A": refs["f"]}
        self.sources = atomic_edit.sources(self.repo, self.sites)

    def result(self, key, value):
        return edit.build(self.repo, self.sites, self.sources, dict(at=key, instead=value))

    def test_one_read_at_a_time_including_unicode_and_precedence(self):
        keys = operands(self.sources, ["A:2", "A:3", "A:4", "A:5"])
        self.assertIn("A:2|step", keys)
        self.assertNotIn("A:2|factor", keys)
        self.assertNotIn("A:5|值", keys)
        self.assertIn(
            "return 值 - (step + 1) * factor", self.result("A:4|step", "step + 1")["code"]["A"]
        )
        self.assertIn("if (值 - factor) > step:", self.result("A:3|值", "值 - factor")["code"]["A"])

    def test_no_stores_ambiguous_sources_comments_or_extra_statements(self):
        for key, value in [
            ("A:2|factor", "step"),
            ("A:5|值", "step"),
            ("A:3|step", "step"),
            ("A:3|step", "0"),
            ("A:3|step", "step): pass\nif (值"),
            ("A:3|step", "missing"),
            ("A:3|step", "print(step)"),
            ("A:3|值", "step # close"),
            ("A:3|step", "(z := 值)"),
        ]:
            with self.subTest(key=key, value=value), self.assertRaises(atomic_edit.EditError):
                self.result(key, value)
