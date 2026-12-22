"""Check the two Click contracts without loading either upstream version."""

import ast
import json
import unittest

from aetheros.history import admit_click as click


class ClickAdmissionTests(unittest.TestCase):
    def test_development_collection_uses_both_upstream_modules(self):
        for mapping in (click.ISSUE, click.NATIVE, click.DRIVER, click.EXPECTED, click.NOTE):
            self.assertEqual(set(mapping), {"C1", "C2"})
        for selectors in click.NATIVE.values():
            self.assertEqual(len(selectors), len(set(selectors)))
            self.assertEqual({s.split("::")[0] for s in selectors},
                             {"upstream/test_options.py", "upstream/test_termui.py"})

    def test_fixed_probe_count_and_no_embedded_assertions(self):
        for case, program in click.DRIVER.items():
            code = ast.parse(program)
            self.assertFalse(any(isinstance(node, ast.Assert) for node in ast.walk(code)))
            self.assertNotIn("EXPECTED", program)
            self.assertNotIn("print(", program)
            self.assertEqual(ast.unparse(code.body[-1].targets[0]), "observations")
            probes = code.body[-1].value.elts
            self.assertEqual(len(probes), len(click.EXPECTED[case]))
            self.assertEqual(len({ast.unparse(node) for node in probes}), 7)
            self.assertEqual(json.loads(json.dumps(click.EXPECTED[case])), click.EXPECTED[case])

    def test_controls_touch_one_unique_anchor_and_preserve_the_original(self):
        anchors = {
            "C1": ("src/click/core.py", b"if value is True and self.is_flag and not self.is_bool_flag:"),
            "C2": ("src/click/termui.py", b"if isinstance(show_default, str):"),
        }
        for case, (path, condition) in anchors.items():
            before = condition + b"\n    pass\n"
            fixed = {path: before, "src/click/testing.py": b""}
            changed = click.wrong(case, fixed)
            self.assertEqual(set(changed), {path})
            self.assertEqual(fixed[path], before)
            self.assertNotIn(condition, changed[path])
            ast.parse(changed[path])
            for contents in ({}, {path: b""}, {path: before * 2}, changed):
                with self.assertRaises(ValueError):
                    click.wrong(case, contents)
        with self.assertRaises(ValueError):
            click.wrong("C3", {})

    def test_no_correct_path_or_symbol_given_to_locator(self):
        for issue in click.ISSUE.values():
            for hint in ("src/", ".py", "get_default", "prompt_for_value", "_build_prompt"):
                self.assertNotIn(hint, issue)
