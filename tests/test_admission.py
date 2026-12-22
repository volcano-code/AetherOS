"""Test receipt integrity and blocked cases without model access or Git dependencies."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from aetheros.history import admission
from aetheros.history.admit_runner import grade_independent, grade_native
from aetheros.history.snapshot import digest
from scripts.aetheros_repo_locator import accepted_case

DATA = Path(__file__).resolve().parents[1] / "docs/evidence/r4-04"
PROTOCOL = "b3335740a5bd7ca58bfd996bdd8cf0767b582a92a599532377fe3eb91bebbb4e"


class AdmissionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = json.loads((DATA / "protocol.json").read_bytes())
        cls.raw = (DATA / "report.json").read_bytes()
        cls.report = json.loads(cls.raw)
        cls.report_hash = (DATA / "report.json.sha256").read_text().split()[0]

    def test_full_non_model_denominator_with_dual_file_task_separate(self):
        self.assertEqual(digest(self.raw), self.report_hash)
        summary = admission.replay(self.plan, PROTOCOL, self.report)
        self.assertEqual(summary["single_file"], ["H1", "H2", "D1", "D2", "C1"])
        self.assertEqual(summary["multi_file"], ["C2"])
        self.assertEqual((summary["verified"], summary["runs"], summary["model_calls"]), (6, 80, 0))
        for result in summary["results"]:
            native, independent = [result["scores"][k] for k in admission.SUITES]
            self.assertLess(native["parent"], native["fixed"])
            self.assertLess(independent["wrong"], independent["fixed"])

    def test_partial_results_cannot_enter_single_file_route(self):
        case = accepted_case(self.plan, PROTOCOL, self.raw, self.report_hash, "C1")
        self.assertEqual(case.edits, ("src/click/core.py",))
        with self.assertRaisesRegex(ValueError, "single-file"):
            accepted_case(self.plan, PROTOCOL, self.raw, self.report_hash, "C2")
        with self.assertRaisesRegex(ValueError, "changed admission"):
            accepted_case(self.plan, PROTOCOL, self.raw + b"\n", self.report_hash, "D1")

    def test_fixed_scope_and_control_metadata_are_digest_bound(self):
        for key in ("image", "negative_control", "native_sha256", "independent_sha256", "issue"):
            bad = deepcopy(self.plan)
            bad["cases"][0][key] = "replaced"
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "unapproved"):
                admission.replay(bad, PROTOCOL, self.report)

    def test_missing_task_missing_repetition_or_reused_receipt(self):
        for change in (lambda rows: rows.pop(), lambda rows: rows[0]["runs"].pop(),
                       lambda rows: rows[1]["runs"][0].update(run_id=rows[0]["runs"][0]["run_id"]),
                       lambda rows: rows[0]["runs"][0].update(observed_sha256="0"*64),
                       lambda rows: rows[0]["runs"][0].update(duration_ms=-1)):
            rows = deepcopy(self.report["groups"])
            change(rows)
            with self.assertRaises(ValueError):
                admission.summarize(self.plan, rows)

    def test_repeated_wrong_control_and_unchanged_baseline_fail_closed(self):
        for variant in ("parent", "wrong"):
            rows = deepcopy(self.report["groups"])
            for row in rows[0]["runs"]:
                if row["variant"] == variant and row["suite"] == "independent":
                    row["matched"] = row["total"]
            with self.assertRaises(ValueError):
                admission.summarize(self.plan, rows)

    def test_changed_summary_not_accepted(self):
        report = deepcopy(self.report)
        report["summary"]["single_file"].append("C2")
        with self.assertRaisesRegex(ValueError, "summary mismatch"):
            admission.replay(self.plan, PROTOCOL, report)

    def test_interrupted_snapshot_is_preserved_and_not_retried(self):
        cases = self.plan["cases"]
        def prepared(c, root, image):
            spec = next(s for s in cases if s["case"]["key"] == c.key)
            return (spec,)
        with TemporaryDirectory() as tmp, patch.object(admission, "prepare", prepared), \
                patch.object(admission, "exercise", side_effect=RuntimeError) as execute:
            folder = Path(tmp) / "run"
            with self.assertRaises(RuntimeError):
                admission.run(Path(tmp), self.plan, PROTOCOL, folder)
            self.assertTrue((folder / "H1/1-parent-native.started").is_file())
            self.assertFalse((folder / "report.json").exists())
            self.assertFalse((folder / "H2").exists())
            with self.assertRaises(FileExistsError):
                admission.run(Path(tmp), self.plan, PROTOCOL, folder)
            execute.assert_called_once()

    def test_pytest_import_skip_or_duplicate_is_not_a_regression(self):
        selector = "tests/sample.py::test_one"
        data = {"pytest": "9.2.0", "exit": 1, "errors": [], "calls": [[selector, "failed"]]}
        self.assertEqual(grade_native(data, [selector])["matched"], 0)
        for changes in ({"errors": ["setup"]}, {"exit": 3}, {"calls": []},
                        {"calls": data["calls"] * 2}, {"calls": [[selector, "skipped"]]}):
            with self.assertRaises(ValueError):
                grade_native(dict(data, **changes), [selector])

    def test_empty_or_type_coerced_output_does_not_pass(self):
        self.assertEqual(grade_independent([[0, False]], [[0, 0]])["matched"], 0)
        with self.assertRaises(ValueError):
            grade_independent([], [[""]])
