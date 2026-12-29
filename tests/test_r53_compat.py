"""Supplemental tests must not silently dilute the original suite."""

import ast
from copy import deepcopy
from unittest import TestCase

from scripts import aetheros_causal_compat as checks


class Packaging(TestCase):
    def test_only_the_unused_module_import_can_change(self):
        src = b"""import pretend
import pytest

class TestVersion:
    @pytest.mark.parametrize('n', [0, 1])
    def test_normalization(self, n):
        assert n < 2

    def test_compare_other(self):
        pretend.stub()
"""
        keep = ["TestVersion::test_normalization"]
        trimmed = checks.without_unused_dependency(src, keep)
        self.assertEqual(trimmed, src.replace(b"import pretend\n", b"\n"))
        expected = ast.parse(src).body[-1].body[0]
        received = ast.parse(trimmed).body[-1].body[0]
        self.assertEqual(
            ast.dump(expected, include_attributes=True), ast.dump(received, include_attributes=True)
        )
        for case in (
            src.replace(b"assert n < 2", b"assert pretend.stub()"),
            src.replace(b"import pretend", b"import missing"),
            src.replace(b"test_compare_other", b"test_unknown"),
        ):
            with self.assertRaises(ValueError):
                checks.without_unused_dependency(case, keep)
        with self.assertRaises(ValueError):
            checks.without_unused_dependency(src, ["TestVersion::test_compare_other"])

    def test_added_zero_case_remains_distinct_from_initial_candidate(self):
        result = checks.panel.read(checks.TARGET)
        self.assertEqual(checks.SEAL, checks.fingerprint(result))
        scores = checks.summary(result)
        self.assertEqual(scores["original_test"], "unreproduced")
        self.assertEqual(scores["simulated_flag"], "passed")
        lower = result["checks"]["F09"]["helper"]
        self.assertEqual(
            [lower[k]["failed"] for k in ("candidate", "corrected", "reference")], [1, 0, 0]
        )
        for key in ("candidate", "reference", "corrected"):
            changed = deepcopy(result)
            changed["checks"]["F09"]["helper"][key]["environment"] = "0" * 64
            with self.assertRaises(ValueError):
                checks.summary(changed)

    def test_different_diff_or_omitted_case_is_rejected(self):
        result = checks.panel.read(checks.TARGET)
        with self.assertRaises(ValueError):
            checks.summary(dict(result, diff="pass"))
        del result["checks"]["F09"]["helper"]["parent"]
        with self.assertRaises(ValueError):
            checks.summary(result)
