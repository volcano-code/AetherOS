"""Check the synthetic controls and driver contract without executing upstream code."""

import ast
import json
import unittest

from aetheros.history import admit_dotenv as cases


class DotenvAdmissionTests(unittest.TestCase):
    def test_distinct_upstream_selectors_and_standalone_drivers(self):
        for mapping in cases.ISSUE, cases.NATIVE, cases.DRIVER, cases.EXPECTED, cases.NOTE:
            self.assertEqual(set(mapping), {"D1", "D2"})
        for case, selectors in cases.NATIVE.items():
            self.assertEqual(len(set(selectors)), len(selectors))
            self.assertTrue(all(s.startswith("tests/test_cli.py::test_") for s in selectors))
            self.assertNotIn(cases.TARGET, cases.ISSUE[case])
            tree = ast.parse(cases.DRIVER[case])
            loops = [node for node in ast.walk(tree) if isinstance(node, ast.For)]
            self.assertEqual(len(loops), 1)
            self.assertEqual(len(loops[0].iter.elts), len(cases.EXPECTED[case]))
            self.assertGreaterEqual(len(cases.EXPECTED[case]), 5)
            self.assertEqual(json.loads(json.dumps(cases.EXPECTED[case])), cases.EXPECTED[case])

    def test_empty_output_and_missing_value_are_different(self):
        for value in ([0, "\n"], [1, ""], [0, "  pale blue  \n"]):
            self.assertIn(value, cases.EXPECTED["D1"])
        self.assertIn([None, "", ""], cases.EXPECTED["D2"])
        self.assertIn(["", "", "/end"], cases.EXPECTED["D2"])

    def test_near_misses_are_single_file_and_require_unique_anchors(self):
        for case, old, new in (
            ("D1", b"click.echo(values[key])", b"click.echo(values[key].strip())"),
            ("D2", b"if v is not None and (override or k not in os.environ)",
             b"if v and (override or k not in os.environ)"),
        ):
            fixed = {cases.TARGET: old, "other.py": b"unchanged"}
            self.assertEqual(cases.wrong(case, fixed), {cases.TARGET: new})
            self.assertEqual(fixed[cases.TARGET], old)
            for bad in (b"", 2 * old):
                with self.assertRaises(ValueError):
                    cases.wrong(case, {cases.TARGET: bad})
        with self.assertRaises(ValueError):
            cases.wrong("unknown", {})


if __name__ == "__main__":
    unittest.main()
