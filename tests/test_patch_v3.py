"""Exercise the public repair protocol using synthetic parent bytes only."""
import json
from unittest import TestCase

from aetheros.history import patch_v3 as editor
from aetheros.history.snapshot import digest


SOURCE = '''import math

def compute(a, b):
    """Preserve this."""
    if b:
        return a / b
    return a
'''
EFFECT = '''def compute(a, b):
    """Preserve this."""
    return lookup(a, b)
'''
RECURSIVE = '''def compute(a, b):
    if b:
        return "递归", compute(b, a)
    return a
'''


def citation(source, start=None, end=None):
    lines = source.splitlines()
    fn = next(i for i, line in enumerate(lines, 1) if line.startswith("def compute("))
    start = start or fn
    end = end or len(lines)
    return dict(start=start, end=end, revision="a"*40, path="src/main.py",
                function_start=fn, symbol="compute",
                sha256=digest("\n".join(lines[start-1:end]).encode()))


def message(start, replacement, end=None, action="edit"):
    return json.dumps(dict(action=action, start=str(start), end=str(start if end is None else end),
                           replacement=replacement))


def change(source, *args, **kwargs):
    return editor.render(source.encode(), citation(source), message(*args, **kwargs))


class TestNumberedEditor(TestCase):
    def test_absolute_labels_host_indent_and_ranges(self):
        cite = citation(SOURCE, start=5)
        lines = "\n".join(SOURCE.splitlines()[4:])
        shown = editor.numbered(cite, lines)
        self.assertIn("5|    if b:", shown)
        self.assertIn("7|    return a", shown)
        result, diff = editor.render(SOURCE.encode(), cite, message(
            5, " if b != 0:\n     return abs(a / b)\n ", 6))
        self.assertEqual(result, SOURCE.replace("if b:", "if b != 0:").replace(
            "return a / b", "return abs(a / b)").encode())
        self.assertIn(b"--- a/src/main.py\n+++ b/src/main.py\n", diff)
        self.assertIn(b"+        return abs(a / b)", diff)
        with self.assertRaisesRegex(ValueError, "range"):
            editor.render(SOURCE.encode(), cite, message(4, "return 2"))
        with self.assertRaisesRegex(ValueError, "citation"):
            editor.render(SOURCE.encode(), dict(cite, sha256="f"*64), message(5, "if not b:"))

    def test_number_disambiguates_duplicate_lines_and_allows_insert(self):
        src = SOURCE.replace("return a / b", "return a")
        self.assertEqual(change(src, 7, "return b")[0], src.replace(
            "\n    return a", "\n    return b").encode())
        self.assertIn(b"    if not a:\n        return b\n    return a",
                      change(src, 7, "if not a:\n    return b", action="insert")[0])

    def test_long_edit_with_a_fresh_local(self):
        block = "\n".join(["value = a"] + ["value = value + 1"]*18 + ["return value"])
        self.assertIn(b"    return value", change(SOURCE, 7, block)[0])
        for replacement in ("return unknown", "arg = arg + 1\nreturn arg",
                            "if a: arg = 1\nreturn arg", "math = 1\nreturn math",
                            "tmp = open('x')\nreturn tmp", "tmp = 1\nreturn tmp()"):
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                change(SOURCE, 7, replacement)

    def test_entry_guard_before_an_existing_effect_only(self):
        guard = "if len(a) == 0: return ''"
        result = change(EFFECT, 0, guard, action="guard")
        self.assertEqual(result[0], EFFECT.replace("    return lookup",
            "    if len(a) == 0:\n        return ''\n    return lookup").encode())
        old = json.dumps(dict(guard=guard))
        self.assertEqual(result, editor.replay_legacy(EFFECT.encode(), citation(EFFECT), old))
        self.assertIn(b"return lookup", change(EFFECT, 3, guard, action="insert")[0])
        with self.assertRaises(ValueError):
            editor.render(EFFECT.encode(), citation(EFFECT), old)
        for invalid in ("return 0", "if not a: return lookup(a)", "if True: return 1",
                        "if not a: return 1\nb=1", "if missing: return 0"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                change(EFFECT, 0, invalid, action="guard")
        with self.assertRaises(ValueError):
            editor.render(EFFECT.encode(), citation(EFFECT, end=2), message(0, guard, action="guard"))

    def test_recursive_pair_swap_requires_exact_surroundings(self):
        line = 'return "递归", compute(a, b)'
        result = change(RECURSIVE, 3, line)
        self.assertEqual(result[0], RECURSIVE.replace("compute(b, a)", "compute(a, b)").encode())
        old = json.dumps(dict(action="edit", before="compute(b, a)", replacement="compute(a, b)"))
        self.assertEqual(result, editor.replay_legacy(RECURSIVE.encode(), citation(RECURSIVE), old))
        for invalid in (line+" # changed", line.replace("a, b", "a, a"), line.replace("a,", "a(),"),
                        line.replace("compute", "other"), line.replace("递归", "changed")):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                change(RECURSIVE, 3, invalid)
        with self.assertRaises(ValueError):
            change(RECURSIVE+"compute = alias\n", 3, line)

    def test_protected_prefix_and_scope(self):
        for bad in ("return lookup(a,b+1)", "return 2", "b = 0\nreturn lookup(a,b)",
                    "if not a: return lookup(b,a)\nreturn lookup(a,b)"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                change(EFFECT, 3, bad)
        for line, text in [(3, "def compute(a,b,c):"), (4, "return 3"), (7, "import math"),
                           (7, "return a.__class__"), (7, "a[0] = 1"), (7, "return a()"),
                           (7, "return a+"), (7, "return a # unchanged")]:
            with self.subTest(text=text), self.assertRaises(ValueError) as error:
                change(SOURCE, line, text)
            self.assertTrue(editor.feedback(str(error.exception)))
        with self.assertRaises(ValueError):
            change(SOURCE+"def other(): return 0\n", 8, "def other(): return 3")

    def test_schema_and_bounds(self):
        one = message(7, "return b")
        self.assertEqual(set(json.loads(one)), set(editor.REPLY))
        self.assertLessEqual(len(editor.SYSTEM.encode()), 1200)
        for text in [one[:-1]+', "start":"7"}', one[:-1]+', "file":"other.py"}',
                     message(-1, "return 1"), message(7, "return b", 6), message(7, "return b", 8),
                     message(5, "return b", 6, action="insert"), message("07", "return b"),
                     message(7, "return b", action="guard"), message(7, ""), message(7, "x"*4097),
                     message(7, "return b\n"*41), message(7, "return b\x00"),
                     message(7, "return b\ud800"), message(7, "return b\t"),
                     json.dumps(dict(json.loads(one), start=7)), json.dumps(editor.STOP)]:
            with self.subTest(text=text[:80]), self.assertRaises(ValueError):
                editor.render(SOURCE.encode(), citation(SOURCE), text)

    def test_repetition_keys_handle_invalid_replies(self):
        a = editor.key(message(7, "return b"))
        self.assertEqual(a, editor.key(message(7, "    return b\n")))
        self.assertNotEqual(a, editor.key(message(6, "return b")))
        self.assertNotEqual(a, editor.key(message(7, "return a")))
        for text in ["", "{", message(0, "", action=""), message("x", "\ud800"),
                     message("y", "x"*60000), message("0"*6000, "")]:
            self.assertIsInstance(editor.key(text), str)
        self.assertNotEqual(editor.feedback("compile_error"), editor.feedback("protected_effect"))
        self.assertNotIn("private", editor.feedback("private"))

    def test_one_bound_numeric_expression_before_effects(self):
        source = ("def compute(a, b):\n    idx = min(a[0], b)\n"
                  "    if idx < b:\n        emit(idx)\n    return idx\n")
        for line, code in [(2, "idx = max(a[1], b - 1)"), (3, "if idx <= b:")]:
            with self.subTest(code=code):
                candidate, _ = change(source, line, code)
                self.assertIn(code.encode(), candidate)
                self.assertIn(b"emit(idx)", candidate)
        with self.assertRaisesRegex(ValueError, "protected_effect"):
            change(source, 2, "idx = max(a[1], b - 1)\nif idx <= b:", 3)
        assigned = ("def compute(a, b):\n    tmp: int = len(a) - 1\n"
                    "    emit(tmp)\n    return tmp\n")
        self.assertIn(b"len(a) - 2", change(assigned, 2, "tmp: int = len(a) - 2")[0])
        for line in ("tmp: int = len(a) - abs(b)", "tmp: float = len(a) - 2"):
            with self.subTest(line=line), self.assertRaises(ValueError):
                change(assigned, 2, line)
        for code in ("other = min(a[0], b)", "idx = min(a[0], b)\nemit(b)",
                     "idx = lookup(a, b)", "idx = a[0]", "idx = min(min(a[0], b), b)",
                     "idx = min(a[0], b.secret)", "idx = min(a[0], x)", "idx = min(a[0], b)\nb=2"):
            with self.subTest(code=code), self.assertRaises(ValueError):
                change(source, 2, code)
        for code in ("if emit(idx) < b:", "if b:", "if a.x < b:", "if idx < unknown:",
                     "while idx < b:", "if idx < b and x:"):
            with self.subTest(code=code), self.assertRaises(ValueError):
                change(source, 3, code)

    def test_protected_uses_and_nonlocals_cannot_change(self):
        for old, new in [("global total\n    total = a", "global total\ntotal = b"),
                         ("a[0] = b + 1", "a[0] = b - 1"),
                         ("a.x = b", "a.x = b - 1"),
                         ("emit(a < b)", "emit(a <= b)"),
                         ("def f(): return a < b", "def f(): return a <= b"),
                         ("x = a.__class__", "x = b.__class__"),
                         ("x = a", "x = max"),
                         ("x = min(a, b)", "x = max(a, b)")]:
            params = "a, b, min" if "min(" in old else "a, b"
            source = f"def compute({params}):\n    {old}\n    emit(b)\n"
            with self.subTest(old=old), self.assertRaises(ValueError):
                change(source, 2, new, 2 + old.count("\n"))
