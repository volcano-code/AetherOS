"""Post-study diagnostics are supplemental and must not relax the frozen grader."""

from copy import deepcopy
import unittest
from aetheros.history import reliable_diagnostics as extra


class Supplemental(unittest.TestCase):
    def test_method_keeps_class_setup_and_omits_unrelated_tests_and_imports(self):
        raw = b"""from __future__ import annotations
import pretend
import collections.abc
import pytest
from packaging import tags

@pytest.fixture
def _disable_musl_detection(monkeypatch):
    monkeypatch.setattr(tags, "value", False)

@pytest.mark.usefixtures("_disable_musl_detection")
class TestSysTags:
    def teardown_method(self):
        tags.clean()

    def test_other(self):
        pretend.call()

    def test_warn_forwarded_to_generic_tags(self, monkeypatch):
        assert tags.value is False
"""
        target = "tests/test_tags.py::TestSysTags::test_warn_forwarded_to_generic_tags"
        selected = extra.extract(raw, target)
        self.assertNotIn(b"pretend", selected)
        self.assertNotIn(b"test_other", selected)
        for line in (
            b"import pytest",
            b"def _disable_musl",
            b"@pytest.mark",
            b"def teardown_method",
            b"assert tags.value",
        ):
            self.assertIn(line, selected)
        with self.assertRaises(ValueError):
            extra.extract(raw.replace(b"tags.value is False", b"pretend.call()"), target)
        with self.assertRaises(ValueError):
            extra.extract(raw.replace(b"def teardown_method", b"def setup_method"), target)
        with self.assertRaises(ValueError):
            extra.extract(raw, "tests/test_tags.py::TestSysTags::test_other")

    def test_never_accept_missing_duplicate_skipped_or_hidden_failure(self):
        parts = [[f"{i:064x}", ""] for i in range(16)]
        record = dict(ok=True, ran=1, parts=parts, skipped=0, failed=0)
        extra.validate_parts(record)
        for change in (
            dict(parts=[]),
            dict(parts=parts[1:]),
            dict(parts=parts[:1] * 16),
            dict(ran=True),
            dict(ok=False),
            dict(skipped=1),
            dict(failed=1),
            dict(parts=parts[:-1] + [["x", ""]]),
        ):
            with self.assertRaises(ValueError):
                extra.validate_parts(dict(record, **change))
        defective = deepcopy(record)
        defective["parts"][0][1] = "TypeError"
        with self.assertRaises(ValueError):
            extra.validate_parts(defective)
        defective.update(ok=False, failed=1)
        extra.validate_parts(defective)

    def test_same_revision_and_subcases_and_failures_are_mandatory(self):
        saved = extra.read(extra.OUTPUT)
        label = "extension-F16"
        originals = extra.read(extra.EV / "extension/native.json")["results"]["F16"]["groups"]
        original = originals[extra.SUBTEST]
        runs = saved["groups"][label][extra.SUBTEST]
        extra.validate_group(extra.SUBTEST, runs, original, ("scoped",))
        for field in ("probe", "environment", "source", "image", "backend"):
            changed = deepcopy(runs)
            changed["scoped"][field] = "0" * 64
            with self.subTest(field=field), self.assertRaises(ValueError):
                extra.validate_group(extra.SUBTEST, changed, original, ("scoped",))
        changed = deepcopy(runs)
        changed["scoped"]["result"]["parts"].reverse()
        with self.assertRaises(ValueError):
            extra.validate_group(extra.SUBTEST, changed, original, ("scoped",))
        changed = deepcopy(runs)
        changed["parent"]["result"] = deepcopy(changed["reference"]["result"])
        with self.assertRaises(ValueError):
            extra.validate_group(extra.SUBTEST, changed, original, ("scoped",))

    def test_extracted_receipt_cannot_change_verdict_or_name(self):
        target = extra.EMPTY[0]
        saved = extra.read(extra.OUTPUT)
        original = extra.read(extra.EV / "blind/native.json")["results"]["F05"]["groups"][target]
        runs = saved["groups"]["blind-F05"][target]
        arms = extra.CASES["blind-F05"][1]
        extra.validate_group(target, runs, original, arms)
        for edits in (
            dict(failed=False),
            dict(failed=0),
            dict(status="dependency_missing"),
            dict(suite="0" * 64),
            dict(failures=[]),
            dict(outcomes="0" * 64),
            dict(environment=original["parent"]["environment"]),
        ):
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                extra.validate_group(
                    target, dict(runs, parent=dict(runs["parent"], **edits)), original, arms
                )

    def test_diagnostics_do_not_change_scores_or_expose_subtest_parameters(self):
        saved = extra.read(extra.OUTPUT)
        self.assertEqual(saved["failures"]["extension-F16"], dict(parent=1, reference=0, scoped=16))
        for scope, collect in (("blind", extra.native.collect), ("extension", extra.trial.collect)):
            expected = collect()
            annotated = extra.dashboard(scope)
            notices = {x["id"]: x.pop("diagnosis") for x in annotated["rows"] if "diagnosis" in x}
            self.assertEqual(annotated, expected)
            self.assertIn("完整文件仍缺少依赖", notices["F05"])
            if scope == "blind":
                self.assertNotIn("F16", notices)
            else:
                self.assertIn("16 个抛出 TypeError", notices["F16"])
                self.assertNotIn("parts", notices["F16"])
                self.assertNotIn("source", notices["F16"])
