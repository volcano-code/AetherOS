"""Static remediation must preserve the model's semantics and every old authorization check."""

import json
import unittest

from aetheros.history.ten_model import obj
from aetheros.workbench import atomic_edit as editor, reliable_edit as edit
from test_r5_edit import fixture


def proposal(at, python):
    return dict(at=at, python=python)


class Decode(unittest.TestCase):
    def setUp(self):
        self.repo, refs = fixture(
            {
                "listify.py": """def collect(items):
    if items:
        return list(items)
    return []

def leaf(path):
    return path.split('\\\\')[-1]

class Item:
    def price(self, x):
        '''Details.
        More details.
        '''
        return x - 2
"""
            }
        )
        self.sites = {"A": refs["collect"], "B": refs["leaf"], "C": refs["Item.price"]}
        self.sources = editor.sources(self.repo, self.sites)

    def decode(self, at, python):
        return edit.build(self.repo, self.sites, self.sources, proposal(at, python))

    def test_exact_envelope_only(self):
        spec = obj(at=dict(type="string", enum=["A:4"]), python=dict(type="string"))
        data = proposal("A:4", "return [0]")
        raw = json.dumps(data)
        for value in [raw, " \n" + raw + " ", "```json\n" + raw + "\n```", "```\n" + raw + "\n```"]:
            self.assertEqual(edit.envelope(spec, dict(finish="stop", response=value))[0], data)
        for value in [
            "text\n" + raw,
            raw + " text",
            "{}",
            "[]",
            raw + raw,
            raw.replace('"A:4"', '"A:4","at":"A:4"'),
            raw.replace("A:4", "A:2"),
            raw.replace("return", "<|endoftext|>return"),
            raw.replace("[0]", "\\ud800"),
        ]:
            with self.subTest(value=value), self.assertRaises(editor.EditError):
                edit.envelope(spec, dict(finish="stop", response=value))
        with self.assertRaisesRegex(editor.EditError, "output_truncated"):
            edit.envelope(spec, dict(finish="length", response=raw))

    def test_structure_and_bracket_repairs(self):
        cases = [
            ("A:2", "items is not None", "if items is not None:"),
            ("A:2", "if items is not None", "if items is not None:"),
            ("A:3", "```python\nreturn tuple(items\n```", "return tuple(items)"),
            ("A:3", "A:3 | tuple(items)", "return tuple(items)"),
            ("A:4", "return [1, 2", "return [1, 2]"),
            ("B:2", r"return path.rsplit('\', 1)[-1]", r"return path.rsplit('\\', 1)[-1]"),
        ]
        for at, wrong, expected in cases:
            with self.subTest(code=wrong):
                fix = self.decode(at, wrong)
                self.assertIn(expected, fix["code"][at[0]])
                self.assertTrue(fix["repairs"])
                self.assertEqual(edit.render(self.repo, self.sites, fix["edits"])[2], fix["diff"])

    def test_do_not_turn_discussion_partial_or_out_of_scope_output_into_python(self):
        for bad in [
            "return items # </think>",
            "return items\nHuman: keep going",
            "B:2 | return items",
            "return tuple([items",
            "return (items]",
            "return 'cat",
            "return missing",
            "import os\nreturn items",
            "return open('x')",
            "return items\n\nclass C: ...",
            "```python\nreturn tuple(items)\n```\nMore text",
        ]:
            with self.subTest(bad=bad), self.assertRaises(editor.EditError):
                self.decode("A:3", bad)

    def test_conditional_early_return_uses_real_expressions_and_not_the_parent(self):
        def guard(condition, value="[]"):
            return edit.build(
                self.repo, self.sites, self.sources, dict(at="A:3", when=condition, value=value)
            )

        self.assertIn(
            "if len(items) == 1:\n            return []", guard("len(items) == 1")["code"]["A"]
        )
        self.assertEqual(
            guard("if items is None:", "return ()")["repairs"], ["guard_header", "guard_return"]
        )
        for test, value in [
            ("True", "None"),
            ("items == items", "[]"),
            ("items is not None", "list(items)"),
            ("items", "open('file')"),
            ("items", "1\n    return []"),
            ("items: pass\nif items", "None"),
            ("x", "1"),
            ("items", "yield 1"),
        ]:
            with self.subTest(test=test, value=value), self.assertRaises(editor.EditError):
                guard(test, value)

    def test_idempotent_branch_and_removed_block_are_not_corrections(self):
        for loc, text in [
            ("A:3", "return list(items) if items == items else []"),
            ("A:2", "if items is None: pass"),
            ("A:2", "return []"),
        ]:
            with self.subTest(text=text), self.assertRaises(editor.EditError):
                self.decode(loc, text)

    def test_readable_fields_are_backed_by_the_actual_class_and_do_not_grant_calls(self):
        repo, refs = fixture(
            {
                "obj.py": """class Total:
    def __init__(self,value,scale):
        self.value=value
        self.scale=scale
        self.save=value
    def price(self):
        return self.value

class Other:
    def __init__(self):
        self.flag=1
"""
            }
        )
        sites = {"A": refs["Total.price"]}
        sources = editor.sources(repo, sites)

        def build(text):
            return edit.build(repo, sites, sources, proposal("A:2", text))

        result = build("return self.value * self.scale")
        self.assertIn("self.value * self.scale", result["diff"])
        for bad in [
            "return self.flag",
            "return self.scale()",
            "return self.save",
            "self.scale=1\nreturn self.value",
            "return self.value.scale",
            "return missing.scale",
            "return self.scale and open('file')",
        ]:
            with self.subTest(text=bad), self.assertRaises(editor.EditError):
                build(bad)

    def test_a_replacement_must_not_silently_discard_the_result_or_bypass_a_branch(self):
        for at, code in [
            ("A:3", "t = list(items)"),
            ("A:3", "pass"),
            ("A:2", "if True:"),
            ("A:2", "if lambda: items:"),
            ("A:2", "if [items]:"),
            ("A:3", "return 4 # /no_think"),
        ]:
            with self.subTest(code=code), self.assertRaises(editor.EditError):
                self.decode(at, code)
        self.assertTrue(self.decode("A:3", "return tuple(items)"))

    def test_inline_guard_requires_an_exact_condition_match(self):
        def build(value):
            return edit.build(
                self.repo,
                self.sites,
                self.sources,
                dict(at="A:2", when="if items is None", value=value),
            )

        self.assertEqual(
            build("if items is None: return ()")["repairs"], ["guard_header", "guard_inline"]
        )
        for value in ("if items: return ()", "if items is None: return (); return 1"):
            with self.assertRaises(editor.EditError):
                build(value)

    def test_multiline_method_doc_does_not_create_module_drift(self):
        item = self.decode("C:5", "return x + 2")
        raw = item["modules"]["listify.py"]
        self.assertEqual(self.repo.files["listify.py"].replace(b"x - 2", b"x + 2"), raw)
        with self.assertRaises(editor.EditError):
            self.decode("C:5", "return open('file')")

    def test_behavior_preserving_noops_and_unreachable_tail(self):
        for text in (
            "return ((list(items)))",
            "return list(items)\nreturn []",
            "return list(items) if True else []",
            "return list(items) if items else list(items)",
            "return list(items) # note",
        ):
            with self.subTest(text=text), self.assertRaises(editor.EditError):
                self.decode("A:3", text)
