import unittest
from aetheros.workbench import atomic_edit as ed, focus_edit as focus, autopilot
from test_r5_edit import fixture


class Focus(unittest.TestCase):
    def setUp(self):
        self.repo, refs = fixture(
            {
                "meter.py": "def units(数量, n):\n    extra = n - 1\n    if 数量 < n:\n        return 数量 - extra\n    return n\n"
            }
        )
        self.sites = {"A": refs["units"]}
        self.text = ed.sources(self.repo, self.sites)
        self.table = focus.catalog(self.text)

    def test_host_preserves_assignment_header_and_return(self):
        for at, x, line in (
            ("A:2", "n + 1", "extra = n + 1"),
            ("A:3", "数量 <= n", "if 数量 <= n:"),
            ("A:4", "return 数量 + extra", "return 数量 + extra"),
        ):
            edits = focus.decode(self.table, dict(at=at, expression=x))
            code, _, _ = ed.render(self.repo, self.sites, edits)
            self.assertIn(line, code["A"])
            self.assertIn("    return n", code["A"])

    def test_no_statement_smuggling_or_invented_names(self):
        for x in ("n; return n", "n\nreturn n", "n # comment", "missing + 1", "open('file')"):
            with self.assertRaises(ed.EditError):
                edits = focus.decode(self.table, dict(at="A:4", expression=x))
                ed.render(self.repo, self.sites, edits)

    def test_no_precomputed_answer_choices(self):
        ticket = autopilot.Ticket("units", [[3]], [["value", 4]], [["value", 2]])
        req = focus.prompt(ticket, self.text, self.table)
        self.assertIn("A:3", req["context"])
        self.assertEqual(req["schema"]["properties"]["expression"], dict(type="string"))
