"""Review the blind holdout transport with fabricated observations, without a checkout."""

import unittest
from unittest.mock import patch

from aetheros.history import blind_checks as checks


class BlindHoldout(unittest.TestCase):
    def setUp(self):
        self.execute = self.enterContext(patch.object(checks.runner, "execute"))
        self.module = b"raise RuntimeError('not importable on host')\n"

    def test_fixed_scope(self):
        self.assertEqual(len(set(checks.READABLE)), 4)
        self.assertNotIn(checks.TARGET.removeprefix("src/"), checks.READABLE)
        self.assertIsNone(checks.NATIVE)
        self.assertNotIn(checks.TARGET, checks.ISSUE)
        for revision in (checks.PARENT, checks.TREE, checks.FIXED, checks.FIXED_TREE):
            self.assertRegex(revision, "^[a-f0-9]{40}$")
        for args in (("N1", self.module, None), ("N3", self.module, b""), ("N3", b"", None),
                     ("N3", b"a" * (512 * 1024 + 1), None)):
            with self.assertRaises(ValueError):
                checks.assess(*args)
        self.execute.assert_not_called()

    def test_distinct_suites_and_contract_checks(self):
        regression = [[out, not copy, a if copy else out, b]
                      for a, b, copy, out in checks.REGRESSION]
        independent = [[out, not copy, a if copy else out, b]
                       for a, b, copy, out in checks.INDEPENDENT]
        independent[0][1] = not independent[0][1]
        independent[1][3] = None
        self.execute.side_effect = [(regression, {"run_id": "r"}), (independent, {"run_id": "i"})]
        r, i = checks.assess("N3", self.module, None)
        self.assertEqual((r["suite"], r["matched"], r["total"]), ("regression", 6, 6))
        self.assertEqual((i["suite"], i["matched"], i["total"]), ("independent", 7, 9))
        self.assertNotEqual(r["collection_sha256"], i["collection_sha256"])
        for call in self.execute.call_args_list:
            image, files, target = call.args
            self.assertEqual(image, checks.PYTEST_IMAGE)
            self.assertEqual(target, checks.TARGET)
            self.assertEqual(files[target], self.module)
            self.assertNotIn(b"expected", files["independent.py"])
            self.assertNotIn(b"observed_sha256", files["independent.py"])

    def test_partial_result_stops_without_fabricating_a_score(self):
        self.execute.return_value = ([{}], {})
        with self.assertRaisesRegex(ValueError, "incomplete"):
            checks.assess("N3", self.module, None)
        self.execute.assert_called_once()
