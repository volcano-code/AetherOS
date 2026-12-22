"""Partial calls must stay visible but never fill an unknown proposal total."""

from copy import deepcopy
import csv
import json
from pathlib import Path
import runpy
import shutil
from tempfile import TemporaryDirectory
import unittest

from scripts.aetheros_oss_diagnosis import ROOT

costs = runpy.run_path(str(ROOT / "costs.py"))


class CostTests(unittest.TestCase):
    def test_first_turn_is_a_lower_bound_and_has_no_test_result(self):
        result = costs["review"](ROOT)
        a, b = result["costs"].values()
        self.assertEqual((a["confirmed_calls"], a["pending_markers"]), (1, 1))
        self.assertEqual(a["confirmed"], dict(prompt_tokens=770, completion_tokens=44,
                                              total_tokens=814, provider_ms=35682))
        self.assertIsNone(a["proposal_tokens"]["total"])
        self.assertIsNone(a["proposal_ms"]["median"])
        self.assertIsNone(b["confirmed"]["total_tokens"])
        self.assertEqual(result["summary"]["valid_pairs"], 0)
        self.assertEqual(result["overall"]["test_runs"], 0)
        self.assertIsNone(result["overall"]["test_ms"])

    def test_partial_hash_and_duplicate_session(self):
        with TemporaryDirectory() as folder:
            sample = Path(folder) / "primary"
            shutil.copytree(ROOT, sample, ignore=shutil.ignore_patterns("supplement"))
            seen = set()
            costs["review"](sample, sessions=seen)
            with self.assertRaisesRegex(ValueError, "partial usage"):
                costs["review"](sample, sessions=seen)
            for name in ("fixed.json", "fixed.started", "edit.started"):
                path = sample / "partial" / name
                raw = path.read_bytes()
                path.write_bytes(raw+b"x")
                with self.assertRaisesRegex(ValueError, "partial evidence"):
                    costs["review"](sample)
                path.write_bytes(raw)

    def test_null_columns_and_empty_slots_survive_csv_export(self):
        result = costs["review"](ROOT)
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "cost.csv"
            costs["export_csv"](out, [result])
            with out.open(encoding="utf-8-sig") as fp:
                rows = list(csv.DictReader(fp))
        self.assertEqual(len(rows), 10)
        self.assertEqual(rows[0]["已知Token合计"], "814")
        self.assertEqual(rows[0]["完整提案Token"], "")
        self.assertEqual(rows[1]["已知Token合计"], "")
        self.assertEqual(rows[1]["提案耗时毫秒"], "")

    def test_medians_and_malformed_counters(self):
        d = costs["distribution"]([1, None, 3, 2, 5])
        self.assertEqual(d, dict(n=4, total=None, observed=11, median=2.5, maximum=5))
        t = json.loads((ROOT / "partial/fixed.json").read_bytes())
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            bad = deepcopy(t)
            bad["metrics"]["usage"][key] = True
            with self.assertRaises(ValueError):
                costs["add_usage"]([("fixed", bad)], set())
