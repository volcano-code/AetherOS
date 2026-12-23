"""Static synthetic patch review. Never execute a generated candidate or import a checkout."""
import ast
from textwrap import indent
import unittest

from aetheros.history import eleven_patch as editor
from aetheros.history.snapshot import digest


SIMPLE = """def compute(items):
    return items
"""

BRANCHES = """INITIAL = 42

def compute(items):
    "Map over valid items."
    if not items:
        return None
    count = len(items)
    result = count + 1
    return result

def other(items):
    return items
"""


def cite(source):
    fn, = [n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == "compute"]
    lines = source.splitlines()[fn.lineno-1:fn.end_lineno]
    return dict(path="src/demo.py", symbol=fn.name, revision="a"*40, start=fn.lineno, end=fn.end_lineno,
                function_start=fn.lineno, sha256=digest("\n".join(lines).encode()))


def apply(source, *edits):
    return editor.render(source.encode(), cite(source), [dict(at=a, new=b) for a, b in edits])


def replace(body):
    return apply(SIMPLE, ("2", body))


class ComprehensionScopes(unittest.TestCase):
    def test_targets_are_visible_in_results_and_filters(self):
        for value in ("[entry for entry in items]", "[entry.strip() for entry in items if entry]",
                      "{word.casefold() for word in items}", "any(not flag for flag in items)",
                      "{key: abs(value) for key, value in items if value}",
                      "[(head, tail) for head, *tail in items if tail]"):
            with self.subTest(value=value):
                candidate, _, _ = replace("return "+value)
                self.assertIn(value.encode(), candidate)

    def test_iterables_guards_nested_scopes_and_exits(self):
        # Inspect name resolution separately from the editor's loop budget.
        def resolve(value):
            editor.lexicals(ast.parse(value).body, {"items"}, set())

        resolve("return [v for row in items if row for v in row if v]")
        resolve("return [[v for v in row] for row in items]")
        for value in ("return [v for v in v]", "return [v for row in items if v for v in row]",
                      "return [v for v in items], v", "return {v: typo for v in items}",
                      "return [[v for v in row] for row in items], row",
                      "return [v for row in items for v in other]"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "unknown_name"):
                resolve(value)

    def test_old_comprehensions_never_export_targets(self):
        source = SIMPLE.replace("return items", "return [part for part in items]")
        with self.assertRaises(ValueError):
            apply(source, ("2", "return [part for part in items] if part else []"))
        apply(source, ("2", "return [part for part in items if part is not None]"))

    def test_bound_targets_do_not_gain_builtin_call_privileges(self):
        for body in ("return [sum(row) for sum, row in items]",
                     "return [row for len, row in items if len(row)]",
                     "return [item for item in missing]", "return [missing for item in items]",
                     "return [item for item in items], item"):
            with self.subTest(body=body), self.assertRaises(ValueError):
                replace(body)

    def test_lexically_valid_iteration_still_respects_loop_budget(self):
        for body in ("return [v for v in reversed(items)]", "return [v for row in items for v in row]",
                     "return [v for v in items], {x for x in items}",
                     "for v in items:\n    return v", "while items:\n    return items"):
            with self.subTest(body=body), self.assertRaisesRegex(ValueError, "new_iteration"):
                replace(body)


class LocalReview(unittest.TestCase):
    def test_only_definite_locals_are_available(self):
        replace("if items:\n    value = items[0]\nelse:\n    value = None\nreturn value")
        replace("value = 1\nvalue += len(items)\nreturn value")
        for body in ("if items:\n    value = items[0]\nreturn value", "value += 1\nreturn value",
                     "before = value\nvalue = items[0]\nreturn before",
                     "value = [v for v in value]\nreturn value"):
            with self.subTest(body=body), self.assertRaisesRegex(ValueError, "unbound_local"):
                replace(body)

    def test_unconditional_exit_leaves_only_the_fallthrough_scope(self):
        for exit_stmt in ("return []", "raise ValueError('no input')"):
            for body in (f"if items:\n    value = items[0]\nelse:\n    {exit_stmt}\nreturn value",
                         f"if not items:\n    {exit_stmt}\nelse:\n    value = items[0]\nreturn value"):
                with self.subTest(body=body):
                    candidate, _, _ = replace(body)
                    self.assertEqual(candidate.decode(), "def compute(items):\n"+indent(body, "    ")+"\n")

    def test_partial_exit_does_not_make_a_conditional_value_definite(self):
        for body in ("if items:\n    value = items[0]\n    return value\nreturn value",
                     "if items:\n    value = 1\nelse:\n    if items is None:\n        return []\nreturn value",
                     "if items:\n    pass\nelse:\n    value = 0\n    raise ValueError()\nreturn value",
                     "if items:\n    return value\nelse:\n    value = 1\nreturn value"):
            with self.subTest(body=body), self.assertRaisesRegex(ValueError, "unbound_local"):
                replace(body)

    def test_loop_exit_only_proves_binding_inside_the_existing_iteration(self):
        source = "def compute(items):\n    for group in items:\n        return group\n    return None\n"
        for stop in ("continue", "break"):
            body = f"if group:\n    value = group[0]\nelse:\n    {stop}\nreturn value"
            with self.subTest(stop=stop):
                apply(source, ("3", body))
                with self.assertRaisesRegex(ValueError, "unbound_local"):
                    apply(source, ("3", body), ("4", "return value"))

    def test_removing_or_delaying_a_previous_assignment(self):
        source = SIMPLE.replace("return items", "memo = items\n    return memo")
        for body in ("return memo[:1]", "first = memo\nmemo = items\nreturn first"):
            with self.subTest(body=body), self.assertRaises(ValueError):
                apply(source, ("2-3", body))

    def test_arguments_and_names_do_not_gain_new_call_permissions(self):
        for body in ("return misspelled", "return items.not_a_field", "return items()",
                     "return items.append(1)", "len = 2\nreturn len", "items = []\nreturn items",
                     "return items[0]()"):
            with self.subTest(body=body), self.assertRaises(ValueError):
                replace(body)
        shadowed = "def compute(items, len):\n    return items\n"
        with self.assertRaises(ValueError):
            apply(shadowed, ("2", "return len(items)"))

    def test_existing_side_effect_statements_are_preserved(self):
        for original, changed in (("emit(items)", "emit(items[1:])"),
                                  ("sink.write(items)", "sink.write(items[0])"),
                                  ("sink.value = items", "sink.name = items"),
                                  ("sink[0] = items", "sink[1] = items")):
            source = "def compute(items, sink):\n    "+original+"\n    return items\n"
            apply(source, ("3", "return items[0]"))
            for update in ("return items[:1]", changed+"\nreturn items[:1]"):
                with self.subTest(original=original, update=update), self.assertRaises(ValueError):
                    apply(source, ("2-3", update))

    def test_no_extra_effects_new_imports_or_nested_definitions(self):
        for body in ("items[0] = 1", "items.value = 1", "del items[0]", "import math",
                     "def helper():\n    return items", "return (lambda: items)()"):
            with self.subTest(body=body), self.assertRaisesRegex(ValueError, "protected_effect"):
                replace(body)


class RelativeEdits(unittest.TestCase):
    def test_recover_margin_once_with_and_without_a_stripped_first_line(self):
        for body in ("first = items[0]\nreturn first", "if items:\n    return items[0]",
                     "if items:\n    return items[0]\nreturn None",
                     "if items:\n    return items[0]\nelse:\n    return None"):
            full = indent(body, "    ")
            for snippet in (body, full, full.lstrip()):
                with self.subTest(snippet=snippet):
                    candidate, _, _ = replace(snippet)
                    self.assertEqual(candidate.decode(), "def compute(items):\n"+full+"\n")

    def test_four_coordinated_edits_use_parent_relative_lines(self):
        edits = [("7", "return result - 1"), ("4", "return 0"),
                 ("6", "result = count + bias"), ("5", "bias = 1\n    count = len(items)")]
        candidate, diff, changes = apply(BRANCHES, *edits)
        self.assertEqual(candidate, apply(BRANCHES, *reversed(edits))[0])
        self.assertEqual([c["at"] for c in changes], ["9", "6", "8", "7"])
        self.assertIn(b"        return 0\n    bias = 1\n    count = len(items)", candidate)
        self.assertIn(b"--- a/src/demo.py\n+++ b/src/demo.py", diff)
        self.assertIn(b"+    result = count + bias", diff)
        self.assertEqual(candidate.decode().split("def other")[1], BRANCHES.split("def other")[1])
        with self.assertRaises(ValueError):
            apply(BRANCHES, *edits[:-1])

    def test_reject_out_of_range_overlapping_malformed_or_stale_requests(self):
        for span in ("0", "1", "2", "08", "8", "10", "-1", "3-1", "7-8", "6-5", "5-6-7"):
            with self.subTest(span=span), self.assertRaisesRegex(ValueError, "line_range"):
                apply(BRANCHES, (span, "return 0"))
        for edits in ([], [dict(at="3", new="return 1")]*5, [dict(at=3, new="return 1")],
                      [dict(at="4", end="4", new="return 1")], [None]):
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                editor.render(BRANCHES.encode(), cite(BRANCHES), edits)
        with self.assertRaisesRegex(ValueError, "overlap"):
            apply(BRANCHES, ("5-6", "result = 0"), ("6", "return 0"))
        with self.assertRaisesRegex(ValueError, "citation differs"):
            editor.render(BRANCHES.replace("return None", "return -1").encode(), cite(BRANCHES),
                          [dict(at="4", new="return 0")])

    def test_full_module_must_compile_and_keep_outer_scope(self):
        with self.assertRaisesRegex(ValueError, "outside_function"):
            editor.check(BRANCHES, BRANCHES.replace("INITIAL = 42", "INITIAL = 100"), cite(BRANCHES))
        with self.assertRaisesRegex(ValueError, "outside_function"):
            editor.check(BRANCHES, BRANCHES.replace("Map over", "Count"), cite(BRANCHES))
        for text in ("return (items", "return items", "2 | return []", "", "return 1\n"*41):
            with self.subTest(text=text), self.assertRaises(ValueError):
                replace(text)
