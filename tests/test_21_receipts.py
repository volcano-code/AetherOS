"""Recount the public workbench receipts independently of their displayed status."""

from copy import deepcopy
import unittest
from aetheros.history import twentyone as study
from aetheros.history.admit_runner import fingerprint


def reseal(row):
    a = row["attempt"]
    a["receipt"] = fingerprint([row["plan"], a["before"], a.get("after"), row["status"]])


class NativeReceipts(unittest.TestCase):
    def setUp(self):
        from aetheros.history import twentyone_product as product

        self.check = product.check_native
        self.data = study.load(study.EV / "native.json")

    def test_directory_and_file_scopes_cannot_be_counted_twice(self):
        result = self.check(self.data)
        self.assertEqual(result["reproduced"], ["H1", "H2", "D1", "D2"])
        self.assertEqual(result["repositories"], 2)
        self.assertEqual(result["directory_pass"], ["D1", "D2"])
        self.assertEqual(result["blocked"], {"H1": "benchmark", "H2": "benchmark"})
        self.assertEqual(result["humanize_modules"]["H2"]["total"], 768)
        self.assertEqual(result["isolated_runs"], 36)
        self.assertEqual(result["generation_calls"], 0)

    def test_same_test_nodes_clean_receipts_and_pinned_sources_are_required(self):
        for field, value in [
            ("cleaned", False),
            ("exited", False),
            ("skipped", 1),
            ("total", 0),
            ("failed", 1),
            ("suite", "d" * 64),
            ("source", "d" * 64),
            ("backend", "f" * 64),
            ("image", "a" * 64),
            ("environment", "c" * 64),
        ]:
            sample = deepcopy(self.data)
            row = sample["targeted"]["D1"]
            row["attempt"]["after"][field] = value
            reseal(row)
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.check(sample)

    def test_cannot_reuse_one_run_or_treat_missing_dependency_as_success(self):
        for fake in ("duplicate", "blocked", "withdrawn", "mismatch", "single", "different"):
            sample = deepcopy(self.data)
            row = sample["directories"]["H1"]
            if fake == "duplicate":
                row["attempt"]["before"]["run"] = sample["targeted"]["H1"]["attempt"]["before"][
                    "run"
                ]
            if fake == "blocked":
                row.update(status="reproduced")
            if fake == "withdrawn":
                del sample["humanize_files"]["H2"]["time"]
            if fake == "mismatch":
                row["plan"]["parent_revision"] = "6" * 40
            if fake == "single":
                del sample["targeted"]["H1"]["attempt"]["after"]
            if fake == "different":
                sample["targeted"]["H2"] = sample["targeted"]["H1"]
            reseal(row)
            with self.subTest(fake=fake), self.assertRaises(ValueError):
                self.check(sample)


class BrowserReceipts(unittest.TestCase):
    def setUp(self):
        from aetheros.history import twentyone_product as product

        self.check = product.check_browser
        self.data = study.load(study.EV / "workbench.json")
        self.native = study.load(study.EV / "native.json")

    def test_desktop_mobile_and_synthetic_editor_comparison(self):
        result = self.check(self.data, self.native)
        self.assertEqual(result["widths"], [375, 1440])
        self.assertEqual(result["human_participants"], 0)
        self.assertTrue(result["matched_decision"])
        self.assertFalse(result["independent_assessment"])
        self.assertEqual(result["invoice_tokens"], 932)
        self.assertEqual(result["repository_tests"], 2)

    def test_review_without_a_suite_is_not_a_verified_fix(self):
        for key, update in [
            ("no-tests", dict(state="passed")),
            ("no-tests", dict(approval="forged")),
            ("supplement", dict(state="located")),
            ("clear", dict(signal="ambiguous")),
            ("static", dict(mcp_calls=1)),
            ("unlocated", dict(role="q8")),
        ]:
            sample = deepcopy(self.data)
            sample["pages"][0]["tasks"][key].update(update)
            with self.subTest(key=key, update=update), self.assertRaises(ValueError):
                self.check(sample, self.native)

    def test_cannot_mix_cli_decision_receipts_or_label_synthetic_as_independent(self):
        for change in (
            lambda s: s.update(human_participants=5),
            lambda s: s["invoice"].update(independent_assessment=True),
            lambda s: s["invoice"]["cli"]["decision"].update(patch="other"),
            lambda s: s["invoice"].update(diff="other"),
            lambda s: s["invoice"]["after"].update(total=0),
            lambda s: s["pages"].pop(),
            lambda s: s["pages"][1].update(incorrect_fix_claims=1),
            lambda s: s["pages"][0]["single"]["timed_out"].update(status="unreproduced"),
        ):
            sample = deepcopy(self.data)
            change(sample)
            with self.assertRaises(ValueError):
                self.check(sample, self.native)


class PublishedProduct(unittest.TestCase):
    def test_cli_verifies_browser_and_repository_receipts_without_a_model(self):
        from scripts import aetheros_twentyone as cli

        result = cli.main(["check-product"])
        self.assertEqual(result["native"]["repositories"], 2)
        self.assertTrue(result["workbench"]["matched_decision"])


class SourceComparisons(unittest.TestCase):
    def test_reconstruction_rejects_a_changed_snapshot_without_running_the_repository(self):
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch
        from aetheros.history import twentyone_product as product

        native = study.load(study.EV / "native.json")
        plan = native["targeted"][next(iter(product.CASES))]["plan"]
        description = {
            k: v for k, v in plan.items() if k not in {"binding", "image", "environment", "runs"}
        }
        description["original"] = "0" * 64
        with (
            patch.object(
                product.Repository,
                "open",
                side_effect=[
                    SimpleNamespace(key=plan["repo"]),
                    SimpleNamespace(key=plan["reference"]),
                ],
            ),
            patch.object(product.native_snapshot, "Registry") as registry,
            patch.object(product.nt, "run", side_effect=AssertionError),
        ):
            registry.return_value.compare.return_value = SimpleNamespace(description=description)
            with self.assertRaisesRegex(ValueError, "dependency drift"):
                product.check_sources(native, Path("upstream"), Path("human"), Path("dotenv"))
            registry.return_value.compare.assert_called_once_with(
                plan["repo"], plan["reference"], plan["suite"]
            )
