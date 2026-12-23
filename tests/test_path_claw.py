"""Validate the supplemental historical fixtures without importing upstream code."""
import ast
import unittest
from unittest.mock import patch

from aetheros.history import holdout_v4, reserve_cases, ten_claw, ten_support
from aetheros.history.path_claw import cohort
from aetheros.ledger.models import canonical_json


class SupplementalClawTests(unittest.TestCase):
    def test_fresh_revisions_and_distinct_functions(self):
        cases = cohort()
        self.assertEqual([c.key for c in cases], ["U08", "U09", "U10"])
        earlier = (*holdout_v4.cohort(), *reserve_cases.cohort(), *ten_claw.cohort())
        used = {v.commit for c in earlier for v in (c.parent, c.fixed)}
        functions = {(c.path, c.symbol) for c in earlier}
        for c in cases:
            self.assertEqual(c.repository, holdout_v4.CLAW)
            self.assertNotIn((c.path, c.symbol), functions)
            functions.add((c.path, c.symbol))
            self.assertEqual(len({c.path, *c.others}), 5)
            self.assertRegex(c.license_sha256, "^[a-f0-9]{64}$")
            for v in (c.parent, c.fixed):
                self.assertNotIn(v.commit, used)
                used.add(v.commit)
                self.assertNotIn(v.commit, c.issue)
            self.assertNotIn(c.symbol, c.issue)
            self.assertNotIn(c.path, c.issue)
            self.assertIsNone(c.native)

    def test_isolated_driver_uses_real_module_and_separate_inputs(self):
        module = b"raise RuntimeError('must never be imported on host')\n"
        for c in cohort():
            c.check_split()
            tree = ast.parse(c.script)
            self.assertIn("call", [n.name for n in tree.body if isinstance(n, ast.FunctionDef)])
            self.assertTrue(any(isinstance(n, ast.ImportFrom) and
                                (n.module or "").startswith("researchclaw") for n in tree.body))
            self.assertFalse(any(isinstance(n, ast.Name) and n.id in {"exec", "eval", "compile"}
                                 for n in ast.walk(tree)))
            with patch.object(ten_support.runner, "execute") as execute:
                collections = set()
                for suite, items in c.examples.items():
                    expected = [canonical_json(value) for _, value in items]
                    execute.return_value = (expected, {})
                    result = c.run(module, suite)
                    collections.add(result["collection_sha256"])
                    self.assertEqual(result["matched"], len(items))
                    self.assertEqual("examples" in result, suite == "public")
                    image, files, target = execute.call_args.args
                    self.assertEqual(image, ten_support.PYTEST_IMAGE)
                    self.assertEqual(target, c.target)
                    self.assertEqual(files[target], module)
                    driver = files["independent.py"]
                    compile(driver, "<driver>", "exec", dont_inherit=True)
                    self.assertNotIn(b"expected", driver)
                    inputs = ast.literal_eval(ast.parse(driver).body[0].value)
                    self.assertEqual(inputs, tuple(x for x, _ in items))
                self.assertEqual(len(collections), 3)
