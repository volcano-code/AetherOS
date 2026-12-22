"""Contracts for the cross-repository cohort. Never execute upstream code on the host."""

from pathlib import Path
import unittest
from unittest.mock import patch

from aetheros.history import checks_v4 as checks
from aetheros.history import holdout, holdout_v3
from aetheros.history.holdout_v4 import CrossCase, cohort
from aetheros.history.pair_agent import View
from aetheros.history.pilot import TASKS


class CrossRepositoryHoldout(unittest.TestCase):
    def setUp(self):
        self.execute = self.enterContext(patch.object(checks.runner, "execute"))
        self.module = b"raise RuntimeError('not executed on host')\n"

    def test_profiles_are_new_and_symbols_are_private(self):
        cases = cohort()
        self.assertEqual([c.key for c in cases], ["Q1", "Q2", "Q3", "Q4"])
        self.assertEqual(len({c.repository for c in cases}), 2)
        self.assertEqual(len({c.target for c in cases}), 4)
        commits = {rev.commit for c in cases for rev in (c.parent, c.fixed)}
        self.assertEqual(len(commits), 8)
        old = (*holdout.cohort(), *holdout_v3.cohort())
        self.assertTrue(commits.isdisjoint(rev.commit for c in old for rev in (c.parent, c.fixed)))
        self.assertTrue(commits.isdisjoint(task.parent for task in TASKS))
        for case in cases:
            self.assertNotIn(case.symbol.split(".")[-1], case.issue)
            self.assertNotIn(case.path, case.issue)
            self.assertNotIn(case.fixed.commit, case.issue)
            self.assertEqual(case.target, checks.TARGET[case.key])
            self.assertEqual(len({case.path, *case.others}), 5)
            self.assertEqual(case.directory("repos"), Path("repos") / case.repository.split("/")[1])
            self.assertRegex(case.license_sha256, r"^[0-9a-f]{64}$")
            view = View({case.target: self.module}, case.parent.commit, case.issue, case.target)
            with patch.object(CrossCase, "inputs", return_value=view), \
                    patch.object(CrossCase, "judge_files", return_value=(b"fixed", None)):
                spec = case.spec("repos")
                self.assertEqual(spec["repository"], case.repository)
                self.assertEqual(spec["license_path"], case.license_path)
                self.assertNotIn("symbol", spec)
        self.execute.assert_not_called()

    def test_disjoint_inputs_and_executable_drivers(self):
        for case in cohort():
            checks.check_split(case.key)
            drivers = []
            for suite in checks.SUITES:
                driver, inputs, expected = checks.build(case.key, suite)
                self.assertEqual(len(inputs), len(expected))
                self.assertGreaterEqual(len(inputs), 2)
                self.assertNotIn(b"expected", driver)
                self.assertNotIn(b"matched", driver)
                compile(driver, "<fixture>", "exec", dont_inherit=True)
                drivers.append(driver)
            self.assertEqual(len(set(drivers)), 3)
        shared = [("foo", "bar"), ("abc", "def")]
        with patch.dict(checks.CASES, Q1=("", lambda suite: shared)):
            with self.assertRaisesRegex(ValueError, "overlapping"):
                checks.check_split("Q1")
        self.execute.assert_not_called()

    def test_only_public_examples_leave_the_grader(self):
        for case in cohort():
            public, regression, independent = (
                checks.build(case.key, suite)[2] for suite in checks.SUITES)
            self.execute.reset_mock()
            self.execute.side_effect = [
                (["error:ValueError", *public[1:]], {}),
                (regression, {}),
                (["wrong", *independent[1:]], {}),
            ]
            probe = case.probe(self.module)
            self.assertEqual(probe["matched"], len(public) - 1)
            for row in probe["examples"]:
                self.assertEqual(row.keys(), {"input", "actual", "expected", "passed"})
                self.assertTrue(all(type(row[k]) is str for k in ("input", "actual", "expected")))
                self.assertIs(row["passed"], row["expected"] == row["actual"])
            first, second = case.assess(self.module, None)
            self.assertEqual(first["matched"], first["total"])
            self.assertEqual(second["matched"], second["total"] - 1)
            for result in first, second:
                self.assertNotIn("examples", result)
            self.assertEqual(len({r["collection_sha256"] for r in (probe, first, second)}), 3)
            self.assertEqual(self.execute.call_count, 3)
            for call in self.execute.call_args_list:
                image, files, target = call.args
                self.assertEqual((image, target), (checks.PYTEST_IMAGE, case.target))
                self.assertEqual(files[target], self.module)
                self.assertIn("independent.py", files)

    def test_admission_requires_reproduction_and_at_least_one_passing_control(self):
        case = cohort()[0]
        view = View({case.target: self.module}, case.parent.commit, case.issue, case.target)
        self.enterContext(patch.object(CrossCase, "inputs", return_value=view))
        self.enterContext(patch.object(CrossCase, "judge_files", return_value=(b"fixed", None)))
        public, reg, ind = (checks.build(case.key, suite)[2] for suite in checks.SUITES)
        for found in (public, ["wrong"] * len(public), ["wrong", *public[1:]]):
            self.execute.side_effect = [(rows, {}) for rows in (
                ["wrong", *reg[1:]], ["wrong", *ind[1:]], reg, ind, found, public)]
            if found[0] == "wrong" and found[1] == public[1]:
                record = case.admit("repos")
                self.assertEqual(record["public"]["parent"]["matched"], len(public) - 1)
            else:
                with self.assertRaisesRegex(ValueError, "bad public"):
                    case.admit("repos")

    def test_reject_unrecognized_inputs_or_malformed_observations(self):
        case = cohort()[0]
        for key, module, suite in (("N1", self.module, "public"), ("Q1", b"", "public"),
                                   ("Q1", b"." * (512 * 1024 + 1), "public"),
                                   ("Q1", self.module, "other")):
            with self.assertRaises(ValueError):
                checks.run(key, module, suite)
        with self.assertRaises(ValueError):
            case.assess(self.module, b"unexpected native test")
        self.execute.assert_not_called()
        for bad in (None, [], ["short"], ["x", "y", 1], ["x", "y", "z" * 1025]):
            self.execute.return_value = (bad, {})
            with self.assertRaises(ValueError):
                case.probe(self.module)
