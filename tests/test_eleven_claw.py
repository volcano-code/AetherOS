"""Offline fixture checks for the fresh AutoResearchClaw regressions."""
import ast
import unittest
from unittest.mock import patch

from aetheros.history import holdout_v4, path_claw, reserve_cases, ten_claw, ten_support
from aetheros.history.eleven_claw import cohort
from aetheros.ledger.models import canonical_json


class ElevenClawTests(unittest.TestCase):
    def test_distinct_historical_revisions_and_targets(self):
        earlier = (*holdout_v4.cohort(), *reserve_cases.cohort(), *ten_claw.cohort(), *path_claw.cohort())
        revisions = {v.commit for c in earlier for v in (c.parent, c.fixed)}
        symbols = {c.symbol for c in earlier}
        cases = cohort()
        self.assertEqual([c.key for c in cases], ["V08", "V09", "V10"])
        self.assertEqual(len({c.path for c in cases}), 3)
        for c in cases:
            self.assertEqual(c.repository, holdout_v4.CLAW)
            self.assertNotIn(c.symbol, symbols)
            symbols.add(c.symbol)
            self.assertNotIn(c.symbol, c.issue)
            self.assertNotIn(c.path, c.issue)
            self.assertEqual(len({c.path, *c.others}), 5)
            self.assertRegex(c.license_sha256, "^[a-f0-9]{64}$")
            for v in (c.parent, c.fixed):
                self.assertNotIn(v.commit, revisions)
                self.assertNotIn(v.commit, c.issue)
                revisions.add(v.commit)

    def test_each_driver_imports_and_calls_only_its_historical_target(self):
        for c in cohort():
            source, adapter = ast.parse(c.script).body
            self.assertIsInstance(source, ast.ImportFrom)
            self.assertEqual(source.module, c.path.removesuffix(".py").replace("/", "."))
            self.assertEqual([i.name for i in source.names], [c.symbol])
            self.assertIsInstance(adapter, ast.FunctionDef)
            self.assertEqual(adapter.name, "call")
            statement, = adapter.body
            self.assertIsInstance(statement, ast.Return)
            self.assertEqual(statement.value.func.id, c.symbol)
            self.assertEqual([x.func.id for x in ast.walk(adapter) if isinstance(x, ast.Call)], [c.symbol])

    def test_disjoint_suites_without_answer_keys_in_the_container(self):
        module = b"raise RuntimeError('must not run on host')\n"
        for c in cohort():
            c.check_split()
            self.assertEqual(len(c.examples["public"]), 3)
            with patch.object(ten_support.runner, "execute") as execute:
                hashes = set()
                for suite, examples in c.examples.items():
                    inputs, expected = zip(*examples, strict=True)
                    answers = [canonical_json(value) for value in expected]
                    execute.return_value = (answers, {})
                    result = c.run(module, suite)
                    hashes.add(result["collection_sha256"])
                    self.assertEqual(result["matched"], len(inputs))
                    self.assertEqual("examples" in result, suite == "public")
                    image, files, target = execute.call_args.args
                    self.assertEqual((image, target), (ten_support.PYTEST_IMAGE, c.target))
                    self.assertEqual(files[target], module)
                    driver = files["independent.py"]
                    compile(driver, "<isolated driver>", "exec", dont_inherit=True)
                    self.assertEqual(ast.literal_eval(ast.parse(driver).body[0].value), inputs)
                    self.assertNotIn(b"expected", driver)
                self.assertEqual(len(hashes), 3)
