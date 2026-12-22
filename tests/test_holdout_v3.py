"""Numeric fixture contracts. Historical modules execute only in the offline backend."""

import unittest
from unittest.mock import patch

from aetheros.history import checks_v3 as checks
from aetheros.history.holdout import cohort as previous
from aetheros.history.holdout_v3 import cohort
from aetheros.history.pilot import TASKS


class NumericHoldout(unittest.TestCase):
    def setUp(self):
        self.execute = self.enterContext(patch.object(checks.runner, "execute"))
        self.module = b"raise RuntimeError('do not import on host')\n"

    def test_new_single_module_tasks_and_private_grading(self):
        cases = cohort()
        self.assertEqual([c.key for c in cases], ["P1", "P2", "P3"])
        self.assertEqual(len({c.pr for c in cases}), 3)
        old = {c.pr for c in previous()} | {
            int(t.slug.split("-")[-1]) for t in TASKS if t.slug.startswith("comfy-")}
        for case in cases:
            self.assertNotIn(case.pr, old)
            self.assertNotEqual(case.parent, case.fixed)
            self.assertEqual(case.target, checks.TARGET[case.key])
            self.assertEqual(len(set((case.path, *case.others))), 5)
            self.assertIsNone(case.native)
            for hidden in (case.path, case.parent.commit, case.fixed.commit, str(case.pr),
                           "get_grid_coords", "LTXVCropGuides", "set_step"):
                self.assertNotIn(hidden, case.issue)
            with self.assertRaises(ValueError):
                case.assess(self.module, b"unexpected native tests")
        self.execute.assert_not_called()

    def test_unknown_keys_and_unapproved_module_bytes_stay_local(self):
        for key, module in (("N1", self.module), ("P1", b""), ("P1", "str"),
                            ("P2", b"a" * (512 * 1024 + 1)), ("P3", None)):
            with self.assertRaises(ValueError):
                checks.assess(key, module, None)
        self.execute.assert_not_called()

    def test_distinct_suites_without_oracle_values(self):
        for case in cohort():
            with self.subTest(key=case.key):
                _, fixtures = checks.SUITES[case.key]
                inputs, a = zip(*fixtures(False), strict=True)
                others, b = zip(*fixtures(True), strict=True)
                self.assertTrue(set(map(repr, inputs)).isdisjoint(map(repr, others)))
                self.execute.reset_mock()
                self.execute.side_effect = [(list(a), {}), ([None, *b[1:]], {})]
                first, second = case.assess(self.module, None)
                self.assertEqual((first["suite"], first["matched"]), ("regression", len(a)))
                self.assertEqual((second["suite"], second["matched"]), ("independent", len(b)-1))
                self.assertNotEqual(first["collection_sha256"], second["collection_sha256"])
                self.assertEqual(self.execute.call_count, 2)
                for call in self.execute.call_args_list:
                    image, files, target = call.args
                    self.assertEqual((image, target), (checks.PYTEST_IMAGE, case.target))
                    self.assertEqual(files[target], self.module)
                    driver = files["independent.py"]
                    compile(driver, "<fixture>", "exec", dont_inherit=True)
                    self.assertNotIn(b"expected", driver)
                    self.assertNotIn(b"matched", driver)

    def test_missing_result_stops_before_the_next_suite(self):
        self.execute.return_value = ([], {})
        for case in cohort():
            self.execute.reset_mock()
            with self.assertRaisesRegex(ValueError, "incomplete"):
                case.assess(self.module, None)
            self.execute.assert_called_once()
