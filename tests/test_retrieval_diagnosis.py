"""Check prefix trade-offs and an unbudgeted candidate-pool diagnostic."""

from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from aetheros.retrieval.benchmark import load_cases
from scripts import aetheros_retrieval_diagnosis as cli
from scripts.verify_retrieval_evidence import EVIDENCE, load_verified


class DiagnosisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = load_cases()
        cls.record = load_verified(EVIDENCE)

    def test_symbol_cutoffs(self):
        results = cli.diagnose(self.record, self.cases)["results"]
        for k, hits, count, complete, recall in (
            (1, 5, 10, 3, 0.40), (2, 10, 20, 8, 0.85), (3, 11, 27, 9, 0.90),
        ):
            with self.subTest(k=k):
                row = results[f"symbol@{k}"]
                self.assertEqual((row["hits"], row["selected"], row["complete"]),
                                 (hits, count, complete))
                self.assertEqual(row["gold"], 12)
                self.assertEqual(row["precision"], hits / count)
                self.assertEqual(row["macro_recall"], recall)
        self.assertEqual(results["symbol@2"]["missing"], ["baggage", "yard"])
        self.assertEqual(results["symbol@3"]["missing"], ["yard"])

    def test_union_is_diagnostic(self):
        report = cli.diagnose(self.record, self.cases)
        self.assertIs(report["union_budget_applied"], False)
        self.assertEqual(report["results"]["union_of_three_top3"], {
            "selected": 41, "hits": 11, "gold": 12, "macro_recall": 0.9,
            "complete": 9, "missing": ["yard"],
        })

    def test_preserve_case_boundary(self):
        # Same source location, but the two snapshots disagree on carton capacity.
        cases = [c for c in self.cases if c["id"] in ("packing_a", "packing_b")]
        record = deepcopy(self.record)
        rows = record["metrics"]["rows"]
        rows[:] = [r for r in rows if r["case_id"] in ("packing_a", "packing_b")]
        results = cli.diagnose(record, cases)["results"]
        self.assertEqual(results["union_of_three_top3"]["hits"], 2)
        self.assertEqual(results["symbol@3"]["complete"], 2)
        stale = next(r for r in rows if r["strategy"] == "symbol")
        stale["citations"][0]["revision"] = "0" * 64
        with self.assertRaises(ValueError):
            cli.diagnose(record, cases)

    def test_prefix_respects_budget_and_empty_precision_is_undefined(self):
        record = deepcopy(self.record)
        for row in record["metrics"]["rows"]:
            if row["strategy"] == "symbol":
                row.update(citations=[], returned=0, truncated=row["ranked"])
        results = cli.diagnose(record, self.cases)["results"]
        self.assertIsNone(results["symbol@3"]["precision"])
        self.assertEqual(results["symbol@3"]["macro_recall"], 0)
        self.assertEqual(results["union_of_three_top3"]["selected"], 41)

    def test_incomplete_or_duplicate_inputs_are_not_silently_dropped(self):
        with self.assertRaises(ValueError):
            cli.diagnose(self.record, [])
        with self.assertRaises(ValueError):
            cli.diagnose(self.record, self.cases + [self.cases[0]])
        record = deepcopy(self.record)
        rows = record["metrics"]["rows"]
        rows.append(rows[1])
        with self.assertRaises(ValueError):
            cli.diagnose(record, self.cases)
        rows.pop()
        rows.pop()
        with self.assertRaises(ValueError):
            cli.diagnose(record, self.cases)

    def test_cli_requires_verified_evidence_and_fails_without_details(self):
        stream = StringIO()
        with tempfile.TemporaryDirectory() as tmp, patch.object(cli, "EVIDENCE", Path(tmp)):
            with redirect_stdout(stream), redirect_stderr(stream):
                self.assertEqual(cli.main([]), 1)
        self.assertEqual(json.loads(stream.getvalue()), {"status": "failed"})

    def test_verifier_exit_cannot_report_success_or_leak_its_message(self):
        for code in (0, "PRIVATE_FAILURE"):
            stream = StringIO()
            with self.subTest(code=code), patch.object(
                cli, "load_verified", side_effect=SystemExit(code)
            ), redirect_stdout(stream), redirect_stderr(stream):
                self.assertEqual(cli.main([]), 1)
                self.assertEqual(json.loads(stream.getvalue()), {"status": "failed"})

    def test_cli_from_outside_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = subprocess.run([sys.executable, "-IB", cli.__file__], cwd=tmp,
                                 capture_output=True, timeout=15, check=True)
        self.assertEqual(run.stderr, b"")
        result = json.loads(run.stdout)
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["source"], self.record["commit"])
        self.assertEqual(result, cli.diagnose(self.record, self.cases))
