"""Offline synthetic edits against authoritative function citations."""

import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from aetheros.history.patch_v2 import render
from aetheros.history.snapshot import digest


def edit(old, new, **extra):
    return json.dumps(dict(action="edit", before=old, replacement=new, **extra))


def apply(source, before, after, symbol="format_total", **kw):
    start = source.splitlines().index(next(s for s in source.splitlines()
                                          if s.strip().startswith("def " + symbol.split(".")[-1] + "("))) + 1
    citation = dict(path="src/a.py", revision="5"*40, symbol=symbol, function_start=start,
                    start=start, end=len(source.splitlines()),
                    sha256=digest("\n".join(source.splitlines()[start-1:]).encode()))
    citation.update(kw)
    return render(source.encode(), citation, edit(before, after))


SIMPLE = '''def format_total(n, x):
    if n == 0:
        return 0
    return n
'''
METHOD = '''class Price:
    def total(self, amount):
        if self.signed:
            return amount
        return 0
'''
LOOP = '''def format_total(items):
    for value in items:
        notify(value)
    return 1
'''
CTOR = '''def format_total(text):
    return Amount(value=text, unit="m")
'''


class PatchTests(unittest.TestCase):
    def test_unique_relative_block_indentation_and_patch_application(self):
        for anchor in ("if n == 0:\n    return 0", "  if n == 0:\n      return 0"):
            result, patch = apply(SIMPLE, anchor, "if n < 0:\n    return -1")
            self.assertEqual(result, SIMPLE.replace("n == 0", "n < 0").replace("return 0", "return -1").encode())
            with TemporaryDirectory() as tmp:
                dest = Path(tmp) / "src/a.py"
                dest.parent.mkdir()
                dest.write_text(SIMPLE)
                subprocess.run(["git", "apply", "--whitespace=error", "-"], check=True,
                               cwd=tmp, input=patch,
                               env=dict(PATH="/usr/bin:/bin", GIT_CONFIG_GLOBAL="/dev/null",
                                        GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL=""))
                self.assertEqual(dest.read_bytes(), result)

    def test_inline_and_single_line_anchor_use_available_argument(self):
        result, _ = apply(SIMPLE, "return n", "if x:\n    return abs(x)\nreturn n")
        self.assertIn(b"    if x:\n        return abs(x)\n    return n", result)
        self.assertIn(b"n <= x", apply(SIMPLE, "n == 0", "n <= x")[0])

    def test_read_attribute_in_method(self):
        changed = apply(METHOD, "return 0", "return int(self.signed)", "Price.total")[0]
        self.assertIn(b"return int(self.signed)", changed)
        for bad in ["return self.other", "self.signed = 2", "return self.signed()"]:
            with self.assertRaisesRegex(ValueError, "^protected_effect$"):
                apply(METHOD, "return 0", bad, "Price.total")

    def test_scope_binding_and_machine_readable_errors(self):
        for old, new, code in [("return", "0", "ambiguous_anchor"), ("return z", "0", "missing_anchor"),
                               ("return n", "return n", "no_change"), ("n == 0", "(n == 0)", "no_change"),
                               ("n == 0", "n ==", "compile_error"), ("n == 0", "wrong", "unknown_name"),
                               ("n, x", "n, x=3", "outside_function"),
                               ("turn n", "turn n\n\nclass X: pass", "outside_function")]:
            with self.subTest(new=new), self.assertRaisesRegex(ValueError, f"^{code}$"):
                apply(SIMPLE, old, new)
        with self.assertRaisesRegex(ValueError, "^invalid_citation$"):
            apply(SIMPLE, "return n", "return n + 1", sha256="0"*64)
        with self.assertRaisesRegex(ValueError, "^ambiguous_anchor$"):
            apply(SIMPLE.replace("return n", "return 0"), "  return 0", "return -1")

    def test_duplicate_fields_and_path_cannot_bypass_schema(self):
        c = dict(path="src/a.py", symbol="format_total", revision="0"*40, start=1, end=4,
                 function_start=1, sha256=digest(SIMPLE.rstrip().encode()))
        for raw, code in [('{"action":1,"action":2}', "invalid_edit_json"),
                          (edit("return n", "return x", path="src/b.py"), "invalid_edit_fields"),
                          (edit("", "return 1"), "invalid_edit_fields"),
                          (edit("return n", "x"*2049), "invalid_edit_fields")]:
            with self.assertRaisesRegex(ValueError, f"^{code}$"):
                render(SIMPLE.encode(), c, raw)

    def test_loop_guard_preserves_every_other_statement(self):
        body = "for value in items:"
        result = apply(LOOP, body, body+"\n    if not value:\n        continue")[0]
        self.assertIn(b"        if not value:\n            continue\n        notify(value)", result)
        for bad in ["if notify(value): continue", "if unknown: continue", "if value: break",
                    "if value: continue\nnotify(value)", "if value: continue\nvalue = 2"]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                apply(LOOP, "notify(value)", bad + "\nnotify(value)")
        with self.assertRaises(ValueError):
            apply(LOOP, "notify(value)", "if not value: continue\nnotify(2)")

    def test_existing_constructor_only_with_same_callee_arguments(self):
        valid = 'value=int(text) if text.strip().isdigit() else 0'
        for name in ("Amount", "types.Amount", "cls"):
            result, _ = apply(CTOR.replace("Amount", name), "value=text", valid)
            self.assertIn(valid.encode(), result)
        for replacement in ('other=text', 'value=text, extra=1', 'value=text.read()',
                            'value=text.strip("abc")', 'value=new_name', 'value=text.isdigit',
                            'value=eval(text)', 'value=globals()', 'value=fresh(text)'):
            with self.subTest(bad=replacement), self.assertRaises(ValueError):
                apply(CTOR, "value=text", replacement)
        with self.assertRaises(ValueError):
            apply(CTOR, "Amount", "Other")
        with self.assertRaises(ValueError):
            apply(CTOR.replace("Amount", "send"), "value=text", valid)

    def test_preserve_effect_inputs_visibility_and_bindings(self):
        for replacement in ("return open('x')", "return n.__class__", "return eval(x)",
                            "import os\nreturn x", "return abs(n=1) if print(x) else n"):
            with self.assertRaises(ValueError):
                apply(SIMPLE, "return n", replacement)
        for text, old, new in [
            ("def format_total(n):\n    if n: notify(n)\n    return 0\n", "if n", "if True"),
            ("def format_total(n):\n    global v\n    return v\n", "return v", "v = n\nreturn 1"),
            ("def format_total(len, x):\n    return x\n", "return x", "return len(x)"),
            ("def format_total(x):\n    def sub(y): return y\n    return x\n", "return x", "return y"),
        ]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                apply(text, old, new)
