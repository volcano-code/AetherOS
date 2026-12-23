"""Synthetic static examples only. No proposed source in these tests is run."""
import ast
import unittest

from aetheros.history import eleven_patch, eleven_preflight


SOURCE = """import math
counter = 0
extra = 0

def convert(value):
    "Example."
    global counter
    counter += 1
    result = value - 1
    return result
"""


def cite(source):
    node, = [n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef)]
    return dict(symbol="Tool.convert" if "class Tool:" in source else "convert", function_start=node.lineno)


def changed(source):
    return source.replace("value - 1", "value + 1")


class CounterDiagnostic(unittest.TestCase):
    def test_frozen_rejection_and_separate_preflight(self):
        original = eleven_patch.check
        with self.assertRaisesRegex(ValueError, "unbound_local"):
            original(SOURCE, changed(SOURCE), cite(SOURCE))
        self.assertIsNone(eleven_preflight.check(SOURCE, changed(SOURCE), cite(SOURCE)))
        self.assertIs(eleven_patch.check, original)
        with self.assertRaisesRegex(ValueError, "unbound_local"):
            original(SOURCE, changed(SOURCE), cite(SOURCE))

    def test_nested_branch_method_and_multiple_counters(self):
        branch = SOURCE.replace("counter += 1", "if value:\n        counter += 1")
        method = SOURCE.replace("def convert(value):", "class Tool:\n    def convert(self, value):")
        head, body = method.split("(self, value):\n")
        method = head+"(self, value):\n"+"".join("    "+line for line in body.splitlines(True))
        multiple = SOURCE.replace("global counter", "global counter, extra").replace(
            "counter += 1", "counter += 1\n    extra -= 2")
        for source in (branch, method, multiple, SOURCE.replace("return result", "return result, counter")):
            with self.subTest(source=source):
                eleven_preflight.check(source, changed(source), cite(source))
        reverse = multiple.replace("counter += 1\n    extra -= 2", "extra -= 2\n    counter += 1")
        with self.assertRaisesRegex(ValueError, "global_effect"):
            eleven_preflight.check(multiple, reverse, cite(multiple))

    def test_reject_global_addition_removal_and_rebinding(self):
        for code in ("global counter, extra\n    counter += 1", "global extra\n    extra += 1",
                     "counter = 0\n    counter += 1", "global counter", "global counter\n    counter = 1",
                     "global counter\n    counter -= 1", "global counter\n    counter += 2",
                     "global counter\n    counter += 1\n    counter += 1",
                     "global counter\n    if value:\n        counter += 1"):
            candidate = changed(SOURCE).replace("global counter\n    counter += 1", code)
            with self.subTest(code=code), self.assertRaises(ValueError):
                eleven_preflight.check(SOURCE, candidate, cite(SOURCE))

    def test_reject_new_uses_even_when_the_name_is_otherwise_visible(self):
        for code in ("counter = value", "counter += value", "del counter", "result = counter",
                     "result = extra", "result = [counter for v in value]",
                     "result = [v for counter in value]", "result = math.floor(value)",
                     "result = [math.floor(v) for v in value]", "result = unknown(value)",
                     "try:\n        result = value\n    except Exception as counter:\n        result = 0"):
            candidate = SOURCE.replace("result = value - 1", code)
            with self.subTest(code=code), self.assertRaises(ValueError):
                eleven_preflight.check(SOURCE, candidate, cite(SOURCE))
        # Existing builtins do not require a module dependency.
        eleven_preflight.check(SOURCE, SOURCE.replace("value - 1", "abs(value)"), cite(SOURCE))

    def test_counter_cannot_move_or_change_control_dependence(self):
        before = SOURCE.replace("counter += 1", "if value:\n        counter += 1")
        with self.assertRaisesRegex(ValueError, "global_effect"):
            eleven_preflight.check(before, changed(before).replace("if value:", "if not value:"), cite(before))
        before = SOURCE.replace("counter += 1", "pass\n    counter += 1")
        for code in ("counter += 1\n    pass", "return value\n    counter += 1"):
            after = changed(before).replace("pass\n    counter += 1", code)
            with self.subTest(code=code), self.assertRaisesRegex(ValueError, "global_effect"):
                eleven_preflight.check(before, after, cite(before))

    def test_unsupported_global_writes_and_local_errors_stay_rejected(self):
        for code in ("counter = value", "counter += value", "counter *= 2", "counter += True"):
            source = SOURCE.replace("counter += 1", code)
            with self.subTest(code=code), self.assertRaisesRegex(ValueError, "unsupported_counter"):
                eleven_preflight.check(source, changed(source), cite(source))
        for code in ("new_value += 1", "result = value.not_a_field", "result = value()",
                     "result = [x for x in x]", "result = value\n    emit(result)"):
            with self.subTest(code=code), self.assertRaises(ValueError):
                eleven_preflight.check(SOURCE, SOURCE.replace("result = value - 1", code), cite(SOURCE))

    def test_module_scope_docstrings_and_original_rules_remain_checked(self):
        for candidate in (SOURCE, changed(SOURCE).replace("Example.", "Different."),
                          changed(SOURCE).replace("counter = 0", "counter = 1"),
                          changed(SOURCE).replace("def convert(value)", "def convert(value, aux)")):
            with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                eleven_preflight.check(SOURCE, candidate, cite(SOURCE))
        ordinary = SOURCE.replace("    global counter\n    counter += 1\n", "")
        for checker in (eleven_patch.check, eleven_preflight.check):
            checker(ordinary, changed(ordinary), cite(ordinary))
            with self.assertRaises(ValueError):
                checker(ordinary, changed(SOURCE), cite(ordinary))
