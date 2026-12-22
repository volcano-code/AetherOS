"""Additional rule is confined to development review of protected first answers."""

import json
import unittest

from aetheros.history import exit_review, function_search
from aetheros.history.pair_agent import View

BASE = """def next_state(x):
    value = previous(x)
    if value is None:
        raise ValueError("missing")
    emit(value)
"""
OUTPUT = """def transform(x):
    value = previous(x)
    size = count(x)
    value = process(value)
    return {"result": value}
"""


def check(source, op, start, replacement, arm="B"):
    task = View({"src/a.py": source.encode()}, "a"*40, "transform next state", "src/a.py")
    cite, = function_search.search(task.files, task.revision, task.issue)
    data = dict(action=op, start=str(start), end=str(start), replacement=replacement)
    if arm == "A":
        data = dict(action="edit", before=source.splitlines()[start-1], replacement=replacement)
    return exit_review.review(task, cite, arm, json.dumps(data))


class ReviewTests(unittest.TestCase):
    def test_none_only_inside_one_existing_guard(self):
        for arm in ("A", "B"):
            rule, result, diff = check(BASE, "edit", 4, "return", arm)
            self.assertEqual(rule, "bare_exit")
            self.assertEqual(result, BASE.replace('raise ValueError("missing")', "return").encode())
            self.assertIn(b"+        return", diff)
        for new in ["return 1", "return value", "return call()", "raise OtherError()",
                    "print(1)\nreturn", "pass"]:
            with self.assertRaises(ValueError):
                check(BASE, "edit", 4, new)

    def test_only_existing_final_data_may_be_returned(self):
        exit_line = 'if size == 0:\n    return {"result": value}'
        rule, _, _ = check(OUTPUT, "insert", 4, exit_line)
        self.assertEqual(rule, "existing_return")
        for extra in [exit_line.replace("value", "x"), exit_line.replace("size", "size()"),
                      exit_line.replace("size", "other"), exit_line + "\nprocess(x)",
                      exit_line.replace("value", "f(value)")]:
            with self.assertRaises(ValueError):
                check(OUTPUT, "insert", 4, extra)

    def test_other_edits_ineligible(self):
        with self.assertRaises(ValueError):
            check(BASE, "edit", 99, "return")
        with self.assertRaises(ValueError):
            check(BASE, "edit", 4, "return\n    emit(x)")
        with self.assertRaises(ValueError):
            check(OUTPUT, "insert", 3, 'if size == 0:\n    return {"result": value}')
