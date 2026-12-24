"""The workbench may retry a final return without relaxing the frozen experiment."""
import unittest

from aetheros.history import eleven_patch
from aetheros.workbench import return_edit
from aetheros.workbench.local_repository import functions


def example(handler="return 0", body="n = int(x)", suffix="", new="return abs(n)"):
    code = (f"def amount(x):\n    try:\n        {body}\n    except ValueError:\n"
            f"        {handler}\n{suffix}    return n\n").encode()
    cite = list(functions("src/calc.py", code, "b"*40))[0][0]
    return code, cite, [dict(at=str(cite["end"]), new=new)]


class FinalReturnTests(unittest.TestCase):
    def test_number_available_after_terminating_except(self):
        for handler in ["return 0", "raise"]:
            with self.subTest(handler=handler):
                args = example(handler=handler)
                with self.assertRaisesRegex(ValueError, "unbound_local"):
                    eleven_patch.render(*args)
                module, diff, changes = return_edit.render(*args)
                self.assertTrue(module.endswith(b"    return abs(n)\n"))
                self.assertIn(b"+    return abs(n)", diff)
                self.assertEqual(changes[0]["new"], "return abs(n)")

    def test_no_fallthrough_handler_or_conditional_binding(self):
        for args in [example(handler="pass"), example(handler="if x:\n            return 0"),
                     example(body="if x:\n            n = int(x)"), example(suffix="    del n\n"),
                     example(suffix="    except TypeError:\n        pass\n"),
                     example(suffix="    finally:\n        pass\n")]:
            with self.assertRaises(ValueError):
                return_edit.render(*args)

    def test_no_new_statement_effect_or_unknown_name(self):
        for new in ["print(n)\nreturn n", "v = 1\nreturn n", "return missing", "return open(n)",
                    "return eval(n)", "return n", "return n + out", "return n.private_field"]:
            with self.subTest(new=new), self.assertRaises(ValueError):
                return_edit.render(*example(new=new))

    def test_only_last_expression_can_change(self):
        code, cite, edits = example()
        for invalid in [[dict(at="3", new="n = x")], edits+[dict(at="3", new="n = x")]]:
            with self.assertRaises(ValueError):
                return_edit.render(code, cite, invalid)
