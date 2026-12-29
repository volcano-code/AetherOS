"""Translate one observed exception without catching unrelated errors."""

import unittest
from aetheros.workbench import causal_translation as tool
from test_r5_edit import fixture
from test_r53_evidence import events
from aetheros.workbench.autopilot import Ticket

SOURCE = """from .numbers import ParseError, decode

class InputError(ValueError):
    pass

def f(raw):
    if not raw:
        raise InputError("blank")
    value = decode(raw)
    return value + 1
"""


def example(source=SOURCE, actual="ParseError", expected="InputError", line=4):
    repo, refs = fixture({"records.py": source})
    parent = [events(2, 4, (line, actual), exc=actual), events(2, 4, 5, outcome=3)]
    ticket = Ticket(
        "Translate invalid numbers to InputError.",
        [["no"], ["2"]],
        [["error", expected], ["value", 3]],
        [t["value"] for t in parent],
    )
    hit = dict(sites={"A": refs["f"]}, observations=parent)
    return repo, ticket, hit


class Translate(unittest.TestCase):
    def test_only_one_call_wrapped_and_assignment_remains_defined_on_normal_exit(self):
        repo, ticket, hit = example()
        choice = tool.find(repo, ticket, hit)
        self.assertEqual(choice["kind"], "translate_error")
        p = choice["proposal"]
        self.assertIn("except ParseError:\n        raise InputError", p["code"]["A"])
        self.assertEqual(p["code"]["A"].count("decode(raw)"), 1)
        self.assertEqual(
            (p["code"], p["modules"], p["diff"]), tool.render(repo, hit["sites"], p["edits"])
        )

    def test_ineligible_source_parent_or_unbound_error(self):
        for kw in [
            dict(expected="OSError"),
            dict(actual="Exception"),
            dict(actual="NameError"),
            dict(actual="UnrelatedError"),
            dict(line=2),
            dict(source=SOURCE.replace("pass", "def __init__(self, reason): pass")),
            dict(source=SOURCE.replace("decode(raw)", "decode(other(raw))")),
            dict(source=SOURCE.replace("value = decode(raw)", "if raw: value = decode(raw)")),
            dict(source=SOURCE.replace("return value + 1", "return missing + value")),
            dict(source=SOURCE.replace("InputError(ValueError)", "InputError(UnknownError)")),
        ]:
            with self.subTest(kw=kw):
                self.assertIsNone(tool.find(*example(**kw)))
        repo, ticket, hit = example()
        ticket.actual[0] = ["error", "Different"]
        with self.assertRaises(ValueError):
            tool.find(repo, ticket, hit)

    def test_nested_change_handler_and_swallowed_exception_are_not_renderable(self):
        repo, ticket, hit = example()
        e = tool.find(repo, ticket, hit)["proposal"]["edits"][0]
        for target, replacement in [
            ("decode(raw)", "decode(1)"),
            ("ParseError", "Exception"),
            ("raise InputError", "return 0"),
            ("raise InputError", "raise InputError()"),
            ("raise InputError", "raise InputError\nvalue=0"),
            ("raise InputError", "raise InputError from None"),
        ]:
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                tool.render(
                    repo, hit["sites"], [dict(e, new=e["new"].replace(target, replacement))]
                )
