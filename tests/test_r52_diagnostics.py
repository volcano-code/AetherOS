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
