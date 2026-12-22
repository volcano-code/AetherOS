"""Synthetic driver tests. Actual historical modules are only run in offline containers."""

import unittest
from unittest.mock import patch

from aetheros.history import holdout_checks as checks


class HoldoutChecks(unittest.TestCase):
    def setUp(self):
        self.execute = self.enterContext(patch.object(checks.runner, "execute"))
        self.module = b"raise RuntimeError('host must not import this module')\n"

    def test_reject_invalid_suite_and_module_before_dispatch(self):
        invalid = [
            ("N1", self.module, b"extraneous"), ("N2", self.module, None),
            ("N2", self.module, b"substitute"), ("N1", "", None), ("N1", b"", None),
            ("N1", b"a" * (512 * 1024 + 1), None), ("N3", self.module, None),
        ]
        for args in invalid:
            with self.subTest(key=args[0]), self.assertRaises(ValueError):
                checks.assess(*args)
        self.execute.assert_not_called()

    def test_distinct_replacement_suites_and_wrong_early_return(self):
        regression, independent = checks._replacement_cases()
        standard = [expected for _, expected in regression]
        # An early return passes single-node examples but skips a later replacement.
        altered = [expected for _, expected in independent]
        altered[0] = independent[0][0]
        self.execute.side_effect = [(standard, {"run_id": "r"}), (altered, {"run_id": "i"})]
        r, i = checks.assess("N1", self.module, None)
        self.assertEqual((r["suite"], r["matched"], r["total"]), ("regression", 5, 5))
        self.assertEqual((i["suite"], i["matched"], i["total"]), ("independent", 7, 8))
        self.assertNotEqual(r["collection_sha256"], i["collection_sha256"])
        for call in self.execute.call_args_list:
            image, files, target = call.args
            self.assertEqual(image, checks.PYTEST_IMAGE)
            self.assertEqual(target, checks.TARGET["N1"])
            self.assertEqual(files[target], self.module)
            self.assertIn("independent.py", files)
            self.assertIn("src/nodes.py", files)
            self.assertNotIn("native/" + checks.NATIVE_PATH, files)

    def test_missing_behavior_observation_rejected(self):
        self.execute.return_value = ([{}], {})
        with self.assertRaisesRegex(ValueError, "incomplete"):
            checks.assess("N1", self.module, None)
        self.execute.assert_called_once()

    def native_fixture(self):
        names = [f"test_example_{i}" for i in range(31)]
        # A synthetic collection exercises the harness path without the upstream source.
        native = "".join(f"    def {name}(self): pass\n" for name in names).encode()
        self.enterContext(patch.object(checks, "NATIVE_SHA", checks.digest(native)))
        results = [[checks.NATIVE_PATH+"::TestNumberConvertExecute::"+name, "passed"]
                   for name in names]
        return native, dict(pytest="9.2.0", exit=0, errors=[], calls=results)

    def test_native_file_is_preserved_and_separate_numeric_checks_detect_rounding(self):
        native, report = self.native_fixture()
        answers = [expected for _, expected in checks._conversion_cases()]
        string = answers[2]
        answers[2] = [string[0], int(float(string[1]))]
        self.execute.side_effect = [(report, {}), (answers, {})]
        n, i = checks.assess("N2", self.module, native)
        self.assertEqual((n["suite"], n["matched"], n["total"]), ("native", 31, 31))
        self.assertEqual((i["suite"], i["matched"], i["total"]), ("independent", 15, 16))
        first, last = self.execute.call_args_list
        path = "native/" + checks.NATIVE_PATH
        self.assertEqual(first.args[1][path], native)
        self.assertNotIn(path, last.args[1])
        self.assertEqual(first.args[1][checks.TARGET["N2"]], self.module)
        self.assertEqual(last.args[1][checks.TARGET["N2"]], self.module)

    def test_native_missing_or_extra_parameter_rejected(self):
        for kind in ("missing", "expanded"):
            native, report = self.native_fixture()
            if kind == "missing":
                report["calls"].pop()
            else:
                report["calls"][0][0] += "[unexpected]"
            self.execute.return_value = (report, {})
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, "collection"):
                checks.assess("N2", self.module, native)
