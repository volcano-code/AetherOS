"""The auxiliary upstream check must never manufacture a submission or a green result."""

from copy import deepcopy
import json
import unittest

from aetheros.history import reliable_native as native
from test_r5_edit import fixture


def runs(*, before=1, candidate=0):
    def summary(failures):
        return dict(
            status="completed",
            suite="same",
            environment="same",
            pytest="p",
            backend="fixed",
            image=native.native_tests.PYTEST_IMAGE,
            total=3,
            failed=failures,
            skipped=0,
            source="src",
        )

    return {"parent": summary(before), "reference": summary(0), "reliable": summary(candidate)}


class UpstreamCheck(unittest.TestCase):
    def test_changed_functions_and_parameters_only(self):
        file = "tests/test_x.py"
        before = {
            file: b"""@parametrize('i',[1])
def test_x(i):
    assert i
class Rule:
    def test_same(self): pass
"""
        }
        other = before[file].replace(b"[1]", b"[1,2]") + b"    def test_added(self): pass\n"
        newer = {
            file: other,
            "tests/conftest.py": b"def test_extra(): pass",
            "tests/sub/test_check.py": b"def test_leaf(): pass",
        }
        self.assertEqual(
            native.changed(before, newer),
            [
                "tests/sub/test_check.py::test_leaf",
                "tests/test_x.py::test_x",
                "tests/test_x.py::Rule::test_added",
            ],
        )
        self.assertFalse(native.changed(before, {file: b"\n# title\n" + before[file]}))
        with self.assertRaises(ValueError):
            native.changed(before, {file: before[file] + b"def test_x(i): pass\n"})

    def test_valid_program_alone_cannot_substitute_a_different_file_diff(self):
        repo, refs = fixture({"sum.py": "def add(x,y):\n    return x-y\n"})
        sites = {"A": refs["add"]}
        point = {"choice": 0, "probes": [{"sites": sites}]}
        s = native.study
        edit = dict(at="A:2", new="return x+y", op="replace")
        code, files, diff = s.atomic_edit.render(repo, sites, [edit])
        for arm, response in [
            ("baseline", {"edits": [edit]}),
            ("reliable", {"fix": dict(at="A:2", python="return x+y")}),
        ]:
            row = dict(
                status="public_pass",
                executed=True,
                selected="fix",
                turn={"response": json.dumps(response)},
                patch=native.fingerprint(diff),
            )
            result = dict(attempts=[row], program=s.digest(code["A"].encode()))
            self.assertEqual(native.modules(repo, point, arm, result), files)
            with self.assertRaises(ValueError):
                native.modules(repo, point, arm, dict(result, program="x"))
            row["patch"] = "x"
            with self.assertRaises(ValueError):
                native.modules(repo, point, arm, result)

    def test_require_failing_parent_green_reference_and_every_changed_method(self):
        def score(tests):
            return native.verdict(tests, "reliable")

        self.assertEqual(score({"a": runs(), "b": runs(before=0)}), "passed")
        self.assertEqual(score({"a": runs(), "b": runs(candidate=1)}), "failed")
        self.assertEqual(score({"a": runs(before=0)}), "unreproduced")
        self.assertEqual(score({}), "no_changed_tests")
        for key, change, want in [
            ("parent", {"status": "dependency_missing"}, "dependency_missing"),
            ("reference", {"failed": 1}, "reference_failed"),
            ("reliable", {"suite": "different"}, "inconclusive"),
            ("reliable", {"status": "inconclusive"}, "inconclusive"),
        ]:
            row = runs()
            row[key].update(change)
            self.assertEqual(score({"a": row}), want)

    def test_no_dropped_or_forged_receipts(self):
        record = {"arms": {"baseline": {"program": None}, "reliable": {"program": "patch"}}}
        batch = {"records": {"F01": record}}
        test = "tests/test_x.py::test_something"
        valid = {"F01": dict(problem=None, groups={test: runs()})}
        counted = native.recount(batch, valid)
        self.assertEqual(
            counted["tasks"]["F01"], {"baseline": "no_submission", "reliable": "passed"}
        )
        with self.assertRaises(ValueError):
            native.recount(batch, {})
        for bad in [{"skipped": 1}, {"status": "passed"}, {"failed": -1}, {"image": "other"}]:
            obj = deepcopy(valid)
            obj["F01"]["groups"][test]["reliable"].update(bad)
            with self.assertRaises(ValueError):
                native.recount(batch, obj)
