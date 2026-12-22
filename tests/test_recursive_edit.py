import json
import unittest

from aetheros.history import recursive_edit
from aetheros.history.snapshot import digest

SOURCE = """def combine(a, b):
    if a:
        return "值", combine(b, a)
    return a
"""
BEFORE = "combine(b, a)"
AFTER = "combine(a, b)"


def check(before=BEFORE, replacement=AFTER, source=SOURCE, end=4):
    ref = "\n".join(source.splitlines()[:end])
    cite = dict(path="src/demo.py", symbol="combine", revision="2"*40, function_start=1,
                start=1, end=end, sha256=digest(ref.encode()))
    response = json.dumps(dict(action="edit", before=before, replacement=replacement))
    return recursive_edit.render(source.encode(), cite, response)


class Swaps(unittest.TestCase):
    def test_exact_name_swap_with_multibyte_column(self):
        result, patch = check()
        self.assertEqual(result, SOURCE.replace(BEFORE, AFTER).encode())
        self.assertIn(b"+        return", patch)

    def test_no_additional_changes_or_calls(self):
        for name in ("other(a, b)", "combine(a, a)", "combine(a, b) # x", "combine(a, b, c)",
                     "combine(a, b())", "obj.combine(a, b)", "combine(a+1, b)", "combine(a, b) or a"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                check(replacement=name)
        with self.assertRaises(ValueError):
            check(end=2)
        with self.assertRaises(ValueError):
            check(before="if a:", replacement="if b:")

    def test_no_shadowing_or_nested_scopes(self):
        for assignment in ("combine = a", "global combine", "def inner(): return 0", "import functools"):
            with self.subTest(stmt=assignment), self.assertRaises(ValueError):
                check(source=SOURCE.replace("    if a:", "    "+assignment+"\n    if a:"), end=5)
        with self.assertRaises(ValueError):
            check(source=SOURCE+"combine = foreign\n")
