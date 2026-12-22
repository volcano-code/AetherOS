"""Behavior contracts for the V4 editor. Only synthetic Python bytes are parsed."""
import json
import unittest

from aetheros.history import patch_v4 as editor
from aetheros.history.snapshot import digest


def citation(source, start=1, end=None):
    lines = source.splitlines()
    end = end or len(lines)
    return dict(path="src/example.py", symbol="compute", revision="a"*40,
                start=start, end=end, function_start=1,
                sha256=digest("\n".join(lines[start-1:end]).encode()))


def message(first, replacement, last=None, action="edit"):
    return json.dumps(dict(action=action, start=str(first), end=str(last if last else first),
                           replacement=replacement))


def change(source, *args, **kwargs):
    return editor.render(source.encode(), citation(source), message(*args, **kwargs))


PURE = """def compute(a, b):
    size = max(a, b)
    tag = label(size)
    width = max(a, b)
    return transform(tag, width=width)
"""

EXIT = """def compute(a, b):
    result = load_value(a)
    count = count_items(b)

    result = transform(result)
    return {"answer": result}
"""

GUARD = """def compute(a, b):
    if a < 0:
        raise ValueError('out of range')
    emit(b)
"""


class PatchTests(unittest.TestCase):
    def test_two_intervals_use_parent_line_numbers(self):
        answer = "delta = a + 1\nsize = max(delta, b)\n@@\nwidth = min(a, b)"
        candidate, patch = change(PURE, "2,4", answer, action="pair")
        self.assertEqual(candidate.decode(), PURE.replace("size = max(a, b)",
                         "delta = a + 1\n    size = max(delta, b)").replace(
                         "width = max", "width = min"))
        self.assertIn(b"--- a/src/example.py", patch)
        self.assertIn(b"+    width = min(a, b)", patch)
        self.assertEqual(set(json.loads(message(2, answer))), set(editor.REPLY))
        self.assertLessEqual(len(editor.SYSTEM.encode()), 1300)

    def test_shadowing_effects_and_partial_success_rejected_atomically(self):
        for second in ["width = open(a)", "width = b.unknown", "width = a()\nwrite(x)",
                       "state.width = a", "a[b] = b", "width = x", "del width",
                       "width = a\ndef other():\n    pass", "import math", "global tag"]:
            with self.subTest(second=second), self.assertRaises(ValueError):
                change(PURE, "2,4", "size = min(a, b)\n@@\n" + second, action="pair")
        with self.assertRaises(ValueError):
            change(PURE, "2,4", "max = a\nsize = b\n@@\nwidth = min(a, b)", action="pair")
        with self.assertRaises(ValueError):
            change(PURE, "2,4", "size = b\n@@\nwidth = a\nreturn 0", action="pair")

    def test_malformed_and_overlapping_intervals(self):
        parts = "size = min(a, b)\n@@\nwidth = min(a, b)"
        for first, last in [("2,2", "2,4"), ("2,3", "3,4"), ("4,2", "4,2"), ("2", "2"),
                            ("1,4", "1,4"), ("2,4", "2,6"), ("02,4", "2,4"), ("0,1", "0,1"),
                            ("2,3,4", "2,3,4"), ("2a,4", "2,4"), ("2,4", "2")]:
            with self.subTest(first=first, last=last), self.assertRaisesRegex(ValueError, "pair_ranges"):
                change(PURE, first, parts, last, "pair")
        for text in (parts.replace("@@", "++"), parts + "\n@@\nother", "\n@@\nwidth = a",
                     "#\n"*41+parts, "#"*4096+parts, parts + "\t", parts + "\ud800"):
            with self.assertRaises(ValueError):
                change(PURE, "2,4", text, action="pair")
        with self.assertRaises(ValueError):
            editor.render(PURE.encode(), citation(PURE, start=3), message("2,4", parts, action="pair"))

    def test_one_local_branch_and_pure_ternary(self):
        for block in ("if a:\n    size = min(a, b)\nelse:\n    size = b",
                      "size = a[0] if isinstance(a, (list, tuple)) else min(a, b)"):
            result, _ = change(PURE, 2, block)
            self.assertIn(b"    tag = label(size)", result)
        for invalid in ("if a: size = b", "if f(a): size = b\nelse: size = a",
                        "if a: other = b\nelse: size = a", "if a: size = f(b)\nelse: size = a",
                        "size = a[0] if b else read(a)", "size = a[0] if b else a.extra"):
            with self.subTest(code=invalid), self.assertRaises(ValueError):
                change(PURE, 2, invalid)

    def test_existing_computation_argument_updates(self):
        for replacement in ("return transform(tag, width=max(1, width - 2))",
                            "return transform(tag, width=(a if b else width))"):
            result, _ = change(PURE, 5, replacement)
            self.assertIn(replacement.encode(), result)
        source = "def compute(a, b):\n    return Output(a.resize(width=5, height=5))\n"
        candidate, _ = change(source, 2, "return Output(a.resize(width=b, height=b // 2))")
        self.assertIn(b"width=b", candidate)
        for code in ("return Output(b.resize(width=b, height=b))",
                     "return Output(a.resize(width=b, height=b, depth=1))",
                     "return Output(a.resize(width=b(), height=b))",
                     "return Output(a.resize(width=a.x, height=b))",
                     "return Output(a.resize(width=1))",
                     "return Output(a.resize(width=b, depth=b))",
                     "return Output(a.resize(**b))",
                     "return Output(a.resize(width=a.__class__, height=1))"):
            with self.subTest(code=code), self.assertRaises(ValueError):
                change(source, 2, code)

    def test_no_rebinding_or_new_operations(self):
        for expression in ("emit(a)", "save(a)", "a.write(b)", "a.append(b)", "getattr(a, 'field')",
                           "compute(a)", "a.compute(a)"):
            source = "def compute(a, b):\n    return " + expression + "\n"
            new = expression.replace("(a", "(b").replace("(b)", "(b+1)")
            with self.subTest(expression=expression), self.assertRaises(ValueError):
                change(source, 2, "return " + new)
        for name in ("max", "lookup"):
            source = f"def compute(a, {name}):\n    return {name}(a)\n"
            with self.assertRaises(ValueError):
                change(source, 2, f"return {name}(a + 1)")

    def test_bare_exit_preserves_existing_condition(self):
        result, _ = change(GUARD, 3, "return")
        self.assertIn(b"    if a < 0:\n        return\n    emit(b)", result)
        for bad in ["pass", "return True", "return b", "return\n    emit(a)"]:
            with self.assertRaises(ValueError):
                change(GUARD, 3, bad)
        with self.assertRaises(ValueError):
            change(GUARD, 2, "if b: return", 3)

    def test_local_guard_returns_existing_result_only(self):
        fragment = 'if count == 0:\n    return {"answer": result}'
        for n in (4, 5):
            result, _ = change(EXIT, n, fragment, action="insert")
            self.assertIn(b"    if count == 0:\n        return", result)
        for bad in (fragment.replace("count", "unknown"), fragment.replace("count", "count()"),
                    fragment.replace("answer", "new"), fragment.replace("result", "f(a)"),
                    fragment + "\nemit(b)"):
            with self.assertRaises(ValueError):
                change(EXIT, 4, bad, action="insert")
        with self.assertRaises(ValueError):
            change(EXIT, 3, fragment, action="insert")
        with self.assertRaises(ValueError):
            editor.render(EXIT.encode(), citation(EXIT, end=4), message(4, fragment, action="insert"))

    def test_preserve_legacy_guard_and_recursive_swap(self):
        legacy = "def compute(a, b):\n    return compute(b, a)\n"
        self.assertIn(b"if not a:", change(legacy, 0, "if not a: return 0", action="guard")[0])
        self.assertIn(b"return compute(a, b)", change(legacy, 2, "return compute(a, b)")[0])
        with self.assertRaises(ValueError):
            change(legacy, 2, "return compute(a, b+1)")

    def test_semantic_repeat_detection(self):
        first = message(2, "return (item['key'])")
        second = message(2, '    return item["key"] # the same semantics')
        self.assertEqual(editor.key(first), editor.key(second))
        self.assertNotEqual(editor.key(first), editor.key(message(2, "return item['other']")))
        self.assertNotEqual(editor.key(first), editor.key(message(3, "return item['key']")))
        key = editor.candidate_key
        self.assertEqual(key(PURE.encode()), key(PURE.replace("max(a, b)", "max(a,b)").encode()))
        self.assertNotEqual(key(PURE.encode()), key(PURE.replace("max", "min").encode()))
        for malformed in ("", "x", "{"*300, message("0"*5000, "x"), message("7", "\ud800")):
            self.assertEqual(len(editor.key(malformed)), 64)
        self.assertNotIn("private", editor.feedback("private"))
        self.assertNotEqual(editor.feedback("changed_call"), editor.feedback("scope_change"))

    def test_scope_and_rollback_boundaries(self):
        for source, data in [
            (PURE + "\ndef other(): return 1\n", message("2,7", "size = b\n@@\nreturn 3", action="pair")),
            (PURE, message(1, "def compute(a, b, c):")),
            (PURE, message("2,4", "size = min(a, b)\n@@\nwidth = x", action="pair")),
            (PURE, message("2,4", "size = a\n@@\nwidth = b\nemit(a)", action="pair")),
            (PURE, message(2, "size = min(a, b)")[:-1]+', "path":"src/other.py"}'),
        ]:
            with self.assertRaises(ValueError):
                editor.render(source.encode(), citation(source), data)
        with self.assertRaisesRegex(ValueError, "citation"):
            editor.render(PURE.encode(), dict(citation(PURE), sha256="f"*64),
                          message("2,4", "size = a\n@@\nwidth = b", action="pair"))

    def test_guard_pair_of_existing_local_assignments_before_external_return(self):
        source = ("def compute(a, b):\n    n = count(a)\n"
                  "    a = a[:-n]\n    b = b[:-n]\n    return Output(a, b)\n")
        block = "if n:\n    a = a[:-n]\n    b = b[:-n]"
        candidate, _ = change(source, 3, block, 4)
        self.assertIn(b"if n:\n        a = a[:-n]\n        b = b[:-n]", candidate)
        for bad in (block.replace("b =", "a ="), block.replace("if n", "if read()"),
                    block.replace("b[:-n]", "use(b)"), block.replace("a =", "a.attr ="),
                    block.replace("b =", "b[0] =")):
            with self.assertRaises(ValueError):
                change(source, 3, bad, 4)

    def test_modified_args_inside_condition_and_independent_pair_limits(self):
        source = ("def compute(a, b):\n    if a:\n        return transform(b)\n"
                  "    return transform(a)\n")
        changed, _ = change(source, "3,4", "return transform(b - 1)\n@@\nreturn transform(a + 1)",
                            action="pair")
        self.assertIn(b"transform(b - 1)", changed)
        for invalid in ("return transform(read(b))", "return transform(b, 0)", "return a(b)",
                        "return transform(b)\nwrite(b)", "return transform(lookup(b))"):
            with self.assertRaises(ValueError):
                change(source, 3, invalid)
        overloaded = ("def compute(a, b):\n    a = b + 1\n    a = a - 1\n"
                      "    b = a + b\n    return Output(a, b)\n")
        with self.assertRaisesRegex(ValueError, "too_many_changes"):
            change(overloaded, "2,4", "a = b + 2\na = a - 3\n@@\nb = a - b", "3,4", "pair")

    def test_header_only_repeats(self):
        self.assertEqual(editor.key(message(2, "if x:")), editor.key(message(2, "if (x):")))
        self.assertNotEqual(editor.key(message(2, "if x:")), editor.key(message(2, "if x: pass")))
        self.assertEqual(editor.key(message(2, "elif a:")), editor.key(message(2, "elif (a):")))
