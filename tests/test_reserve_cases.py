"""Reserve cohort contracts. No upstream checkout or model needed."""
import unittest
from unittest.mock import patch

from aetheros.history import function_search, holdout, holdout_v3, holdout_v4
from aetheros.history import reserve_checks as checks
from aetheros.history.pair_agent import View
from aetheros.history.pilot import TASKS
from aetheros.history.reserve_cases import ReserveCase, _check_complete, cohort


class ReserveContracts(unittest.TestCase):
    def setUp(self):
        self.execute = self.enterContext(patch.object(checks.runner, "execute"))
        self.module = b"raise RuntimeError('do not import on host')\n"

    def test_fresh_targets_and_pinned_receipts(self):
        cases = cohort()
        self.assertEqual([c.key for c in cases], ["K1", "K2"])
        self.assertEqual({c.repository for c in cases}, {holdout_v4.COMFY, holdout_v4.CLAW})
        earlier = (*holdout.cohort(), *holdout_v3.cohort(), *holdout_v4.cohort())
        old_revisions = {rev.commit for c in earlier for rev in (c.parent, c.fixed)}
        old_revisions.update(t.parent for t in TASKS)
        old_inputs = {path for c in earlier for path in (c.path, *c.others)}
        for case in cases:
            self.assertNotIn(case.path, old_inputs)
            self.assertNotIn(case.parent.commit, old_revisions)
            self.assertNotIn(case.fixed.commit, old_revisions)
            self.assertNotEqual(case.parent, case.fixed)
            self.assertEqual(case.target, checks.TARGET[case.key])
            self.assertEqual(len({case.path, *case.others}), 5)
            self.assertRegex(case.license_sha256, "^[a-f0-9]{64}$")
            self.assertNotIn(case.symbol.split(".")[-1], case.issue)
            self.assertNotIn(case.path, case.issue)
            self.assertNotIn(case.fixed.commit, case.issue)
            with self.assertRaises(ValueError):
                case.assess(self.module, b"unexpected native check")
        self.execute.assert_not_called()

    def test_refuses_truncated_target_or_overlapping_inputs(self):
        _check_complete(b"class Demo:\n    def read(self):\n        return 1\n", "Demo.read")
        with self.assertRaisesRegex(ValueError, "truncated"):
            _check_complete(b"def read():\n    return '" + b"x"*function_search.MAX_BYTES + b"'\n", "read")
        for case in cohort():
            checks.check_split(case.key)
            _, _, suites = checks.CASES[case.key]
            for label in ("regression", "independent"):
                with patch.dict(suites, {label: [suites["public"][0], *suites[label][1:]]}):
                    with self.assertRaisesRegex(ValueError, "overlapping"):
                        checks.check_split(case.key)
        self.execute.assert_not_called()

    def test_public_feedback_contains_no_private_examples(self):
        for case in cohort():
            self.execute.reset_mock()
            expected = {s: checks.build(case.key, s)[2] for s in checks.SUITES}
            self.execute.side_effect = [
                (["error:TypeError", *expected["public"][1:]], {}),
                (expected["regression"], {}),
                (expected["independent"], {}),
            ]
            public = case.probe(self.module)
            self.assertEqual(public["matched"], public["total"]-1)
            for row in public["examples"]:
                self.assertEqual(set(row), {"input", "expected", "actual", "passed"})
                self.assertTrue(all(type(row[k]) is str for k in ("input", "actual", "expected")))
                self.assertIs(row["passed"], row["actual"] == row["expected"])
            private = case.assess(self.module, None)
            self.assertEqual([t["suite"] for t in private], ["regression", "independent"])
            for result in private:
                self.assertNotIn("examples", result)
                self.assertEqual(result["matched"], result["total"])
            self.assertEqual(len({r["collection_sha256"] for r in [public, *private]}), 3)
            self.assertEqual(self.execute.call_count, 3)
            for call in self.execute.call_args_list:
                image, files, target = call.args
                self.assertEqual((image, target, files[target]), (checks.PYTEST_IMAGE, case.target, self.module))
                driver = files["independent.py"]
                compile(driver, "<reserve>", "exec", dont_inherit=True)
                self.assertNotIn(b"expected", driver)

    def test_admission_rejects_total_failure_or_error_as_reproduction(self):
        case = cohort()[0]
        files = {"src/" + p: self.module for p in (case.path, *case.others)}
        files[case.target] = f"def {case.symbol}():\n    return 1\n".encode()
        view = View(files, case.parent.commit, case.issue, case.target)
        self.enterContext(patch.object(ReserveCase, "inputs", return_value=view))
        self.enterContext(patch.object(ReserveCase, "judge_files", return_value=(b"fixed", None)))
        public, reg, ind = [checks.build(case.key, s)[2] for s in checks.SUITES]
        for parent in (["wrong", *public[1:]], ["wrong"] * len(public), ["error:ValueError", *public[1:]]):
            self.execute.side_effect = [(r, {}) for r in (
                ["wrong", *reg[1:]], ["wrong", *ind[1:]], reg, ind, parent, public)]
            if parent[0] == "wrong" and parent[1] == public[1]:
                result = case.admit("unavailable")
                self.assertEqual(result["public"]["parent"]["matched"], len(public)-1)
            else:
                with self.assertRaises(ValueError):
                    case.admit("unavailable")

    def test_invalid_receipts_and_unknown_suites_fail_closed(self):
        for key, module, suite in (("Q1", self.module, "public"), ("K1", b"", "public"),
                                   ("K1", self.module, "other"), ("K2", "."*10, "regression")):
            with self.assertRaises(ValueError):
                checks.run(key, module, suite)
        self.execute.assert_not_called()
        for malformed in ([], ["partial"], ["ok", None, "ok"], ["a", "b", "c"*1025]):
            self.execute.return_value = (malformed, {})
            with self.assertRaises(ValueError):
                cohort()[0].probe(self.module)
