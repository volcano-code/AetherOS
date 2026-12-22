"""Only synthetic source and local patch application. No model or upstream repository."""

import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from aetheros.history.pair_edit import render
from aetheros.history.snapshot import digest

SOURCE = b'''def other(n):
    return n

def format_total(n, amount):
    if n == 0:
        return "none"
    return f"{n}: {amount:.1f}"
'''
CITATION = dict(path="src/demo/money.py", symbol="format_total", function_start=4, start=5, end=7,
                revision="f"*40, sha256=digest(b"\n".join(SOURCE.splitlines()[4:])))


def edit(before, after):
    return json.dumps(dict(action="edit", before=before, replacement=after))


class PairEditTests(unittest.TestCase):
    def test_expression_yields_exact_applicable_git_patch(self):
        result, patch = render(SOURCE, CITATION, edit("{amount:.1f}", "{abs(amount):.1f}"))
        self.assertEqual(result, SOURCE.replace(b"{amount:", b"{abs(amount):"))
        self.assertTrue(patch.startswith(b"--- a/src/demo/money.py\n+++ b/src/demo/money.py\n"))
        with TemporaryDirectory() as tmp:
            dest = Path(tmp) / CITATION["path"]
            dest.parent.mkdir(parents=True)
            dest.write_bytes(SOURCE)
            subprocess.run(["git", "apply", "--whitespace=error", "-"], cwd=tmp, input=patch,
                           check=True, env=dict(PATH="/usr/bin:/bin", GIT_CONFIG_NOSYSTEM="1",
                                                GIT_CONFIG_GLOBAL="/dev/null", GIT_ALLOW_PROTOCOL=""))
            self.assertEqual(dest.read_bytes(), result)

    def test_multiline_and_class_method(self):
        block = 'if n == 0:\n        return "none"'
        result, _ = render(SOURCE, CITATION, edit(block, 'if not n:\n        return ""'))
        self.assertIn(b"if not n:", result)
        method = b"class A:\n    def value(self, n):\n        return n\n"
        bound = dict(CITATION, symbol="A.value", start=3, end=3, function_start=2,
                     sha256=digest(b"        return n"))
        self.assertIn(b"return abs(n)", render(method, bound, edit("return n", "return abs(n)"))[0])

    def test_wrong_citation_and_outside_lines_are_rejected(self):
        for change in (dict(path="../money.py"), dict(path="src/unsafe\n.py"),
                       dict(symbol="other"), dict(sha256="a"*64), dict(start=0),
                       dict(end=8), dict(start=True), dict(function_start=3), dict(revision="")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                render(SOURCE, dict(CITATION, **change), edit("n == 0", "n < 0"))
        for before in ["n", "return", "return n", "format_total", "nonexistent", ""]:
            with self.subTest(before=before), self.assertRaises(ValueError):
                render(SOURCE, CITATION, edit(before, "abs(n)"))

    def test_invalid_json_shape_and_no_op_edits(self):
        for response in ('{"action":"edit","action":"edit","before":"0","replacement":"2"}',
                         '{"action":"edit","before":"0","replacement":"2","path":"src/demo/money.py"}',
                         '{"action":"edit","before":"0","replacement":true}', '{}', '[]', 'null',
                         '{"action":"stop","before":"","replacement":""}',
                         edit("n == 0", "n == 0"), edit("n == 0", "(n == 0)"),
                         edit("n == 0", "n =="), edit("n == 0", "n" * 5000)):
            with self.subTest(response=response[:40]), self.assertRaises(ValueError):
                render(SOURCE, CITATION, response)

    def test_signature_other_scope_and_side_effects_rejected(self):
        all_lines = dict(CITATION, start=4, sha256=digest(b"\n".join(SOURCE.splitlines()[3:])))
        with self.assertRaises(ValueError):
            render(SOURCE, all_lines, edit("n, amount", "n, amount=1"))
        for replacement in ('return 1\nx = 0', 'return 1\n\ndef extra(): return 1',
                            'import math\n    return 1', 'print(n)\n    return 1',
                            'return open("file")', 'return globals()', 'return getattr(n, "x")',
                            'return n.__class__', 'return eval(n)', 'return n.read()',
                            'while True: pass', 'break', 'return 0\n    global amount'):
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                render(SOURCE, CITATION, edit('return f"{n}: {amount:.1f}"', replacement))
