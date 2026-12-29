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

    def test_unpack_binds_on_success_only(self):
        import ast

        for lhs in ("tag, raw", "[tag, raw]"):
            fn = ast.parse(f"def f(x):\n    {lhs}=x\n    return tag,raw").body[0]
            before = ast.dump(fn)
            self.assertEqual(tool._bindings(fn, set())[3], {"x", "tag", "raw"})
            self.assertEqual(before, ast.dump(fn))
        for body in (
            "tag, raw=raw",
            "tag, *raw=x",
            "tag, self.raw=x",
            "tag, (raw, y)=x",
            "if x:\n        tag, raw=x",
            "try:\n        tag, raw=x\n    except:\n        pass",
        ):
            fn = ast.parse("def f(x):\n    " + body + "\n    return tag,raw").body[0]
            with self.subTest(body=body), self.assertRaises(ValueError):
                tool._bindings(fn, set())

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


class Siblings(unittest.TestCase):
    def examples(self, call="decode"):
        src = (
            SOURCE
            + "\n"
            + SOURCE[SOURCE.index("class InputError") :]
            .replace("InputError", "SecondError")
            .replace("def f(", "def g(")
            .replace("decode(raw)", call + "(raw)")
        )
        repo, refs = fixture({"records.py": src})
        first = example()[1:]
        second = example(expected="SecondError")[1:]
        for (_, h), tag in zip([first, second], "fg"):
            h["sites"] = {"A": refs[tag]}
        return repo, [first, second]

    def trace(self, code, driver, inputs):
        error = "InputError" if "def f(" in code else "SecondError"
        return [events(2, 4, 5, 6, 7, exc=error), events(2, 4, 5, 8, outcome=3)]

    def test_two_public_contracts_and_original_upstream_tests(self):
        from scripts import aetheros_causal_siblings as s
        from copy import deepcopy

        data = s.audit.trial.read(s.TARGET)
        self.assertEqual(s.SEAL, s.fingerprint(data))
        self.assertEqual(s.summary(data), {"wheel": "failed", "sdist": "failed", "both": "passed"})
        for field, value in (("skipped", 1), ("source", "0" * 64)):
            broken = deepcopy(data)
            first = next(iter(broken["native"]["groups"].values()))
            first["both"][field] = value
            with self.assertRaises(ValueError):
                s.summary(broken)

    def test_composition_preserves_each_handler(self):
        repo, tasks = self.examples()
        merged = tool.siblings(repo, tasks, self.trace)
        self.assertEqual(
            merged, dict(tool.siblings(repo, tasks[::-1], self.trace), singles=merged["singles"])
        )
        source = merged["modules"]["records.py"]
        self.assertEqual(source.count(b"except ParseError:"), 2)
        self.assertEqual(source.count(b"raise InputError"), 2)
        self.assertEqual(source.count(b"raise SecondError"), 2)
        self.assertEqual(repo.files["records.py"].count(b"except ParseError:"), 0)

    def test_wrong_cause_failed_entry_and_overlapping_changes_are_ineligible(self):
        repo, tasks = self.examples("read_other")
        self.assertIsNone(tool.siblings(repo, tasks, self.trace))
        repo, tasks = self.examples()
        self.assertIsNone(tool.siblings(repo, tasks, lambda *args: []))
        with self.assertRaises(ValueError):
            tool.siblings(repo, [tasks[0]] * 2, self.trace)
        with self.assertRaises(ValueError):
            tool.siblings(repo, tasks[:1], self.trace)
        self.assertIsNone(tool.siblings(repo, tasks, lambda *args: tasks[0][1]["observations"]))
