"""The released receipts, comparisons, attribution and active workbench must agree."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
import asyncio
import json
import shutil
from types import SimpleNamespace

from aetheros.history import compact_trial, twenty, twenty_review as release, twenty_score
from aetheros.workbench import linked_jobs, long_agent
from scripts import aetheros_twenty as cli


class Archive(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old = twenty.legacy()

    def test_released_check_needs_neither_git_roots_nor_inference(self):
        with (
            mock.patch.object(long_agent, "transport", side_effect=AssertionError("inference")),
            mock.patch.object(twenty.base, "public", side_effect=AssertionError("Git")),
            mock.patch.object(twenty_score, "grade", side_effect=AssertionError("execution")),
        ):
            args = SimpleNamespace(mode="check", scope="primary", repositories=[], folder=twenty.EV)
            report = asyncio.run(cli.batch(args))
        self.assertEqual(report["preferred_policy"], linked_jobs.PREFERRED_POLICY)
        self.assertEqual(set(report["metrics"]), set(release.GROUPS))
        self.assertEqual(set(report["funnel"]), {"baseline", *release.PAIRED})
        self.assertNotIn("diagnostic", report["synthetic"])
        self.assertTrue(report["synthetic"]["primary"]["matched"])
        self.assertFalse(report["synthetic"]["primary"]["passed"])
        self.assertTrue(report["synthetic"]["compact"]["passed"])
        self.assertFalse(all(report["compact_gates"].values()))
        for scope in release.PAIRED:
            self.assertEqual(report["metrics"][scope]["tasks"], 12)
        self.assertEqual(report["metrics"]["diagnostic"]["tasks"], 2)
        self.assertEqual(all(report["gates"].values()), report["preferred_policy"] == "guided")

    def test_cannot_overwrite_a_receipt_then_recompute_the_archives_own_manifest(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            for name in (*release.FILES, "manifest.json"):
                dst = root / name
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(twenty.EV / name, dst)
            release.check_files(root)
            file = root / "compact" / "frozen.json"
            file.write_bytes(file.read_bytes() + b" ")
            with self.assertRaisesRegex(ValueError, "compact/frozen"):
                release.check_files(root)
            (root / "manifest.json").write_text(json.dumps(release.manifest(root)))
            with self.assertRaisesRegex(ValueError, "manifest"):
                release.check_files(root)

    def test_original_and_given_location_evidence_are_not_interchangeable(self):
        p = twenty.load(twenty.EV / "plan.json")
        for scope in ("primary", "diagnostic"):
            b = twenty.load(twenty.EV / scope / "frozen.json")
            r = twenty.load(twenty.EV / scope / "report.json")
            other = "primary" if scope == "diagnostic" else "diagnostic"
            with self.assertRaises(ValueError):
                twenty.seal(p, b, other)
            with self.assertRaises(ValueError):
                twenty_score.summarize(self.old, p, b, {}, scope)
            moved = deepcopy(r["grades"])
            first = next(iter(moved.values()))
            first["arms"]["agent"]["status"] = "passed"
            with self.assertRaises(ValueError):
                twenty_score.summarize(self.old, p, b, moved, scope)

    def test_compact_controls_must_match_for_every_task_and_event(self):
        p = twenty.load(compact_trial.EV / "plan.json")
        b = twenty.load(compact_trial.EV / "frozen.json")
        compact_trial.seal(self.old, p, b)
        original = b["records"]["E01"]
        for fault in (
            "location",
            "pure",
            "diagnostic",
            "receipt",
            "focus",
            "events",
            "counts",
            "profile",
        ):
            changed = deepcopy(original)
            audit = changed["audit"]
            a = audit["arms"]["agent"]
            if fault == "location":
                audit["location"]["choice"] = None
            elif fault == "pure":
                audit["arms"]["pure"]["status"] = "other"
            elif fault == "diagnostic":
                a["turns"][0]["request_sha256"] = "0" * 64
            elif fault == "receipt":
                a["turns"][1]["response"] = "{}"
            elif fault == "profile":
                a["turns"][1]["model"] = "other"
            elif fault == "focus":
                a["focus"].pop()
            elif fault == "events":
                a["events"][-1]["executed"] = not a["events"][-1]["executed"]
            else:
                a["decision"]["counts"]["model_executions"] += 1
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                compact_trial.check_record(self.old, "E01", changed, set())
        seen = set()
        compact_trial.check_record(self.old, "E01", original, seen)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            compact_trial.check_record(self.old, "E01", original, seen)

    def test_tasks_not_admitted_to_grading_never_inflate_execution_coverage(self):
        review = twenty.load(twenty.EV / "review.json")
        for group in release.PAIRED:
            r = twenty.load(twenty.EV / group / "report.json")
            stats = review["groups"][group]
            checked = [k for k, g in r["grades"].items() if g["arms"]["agent"]["observations"]]
            self.assertEqual(stats["checked_tasks"], checked)
            self.assertEqual(
                stats["checked_inputs"], sum(r["grades"][k]["hidden"] for k in checked)
            )
            self.assertEqual(
                stats["coverage"]["passed"], len(checked) - len(stats["independent_mismatches"])
            )
            self.assertEqual(stats["located_only"]["tasks"], 10)
            self.assertEqual(12, sum(x["tasks"] for x in stats["by_repo"].values()))
            self.assertEqual(
                stats["feedback"]["model_recovered_after_execution"], r["metrics"]["recovered"]
            )
        self.assertFalse(review["groups"]["diagnostic"]["qualified_for_paired_credit"])

    def test_offline_board_is_a_view_of_the_sealed_attempts(self):
        page = (twenty.EV / "report.html").read_text(encoding="utf-8")
        tag = '<script id="data" type="application/json">'
        self.assertEqual(page.count(tag), 1)
        self.assertIn("connect-src 'none'", page)
        data = json.loads(page.split(tag, 1)[1].split("</script>", 1)[0])
        self.assertEqual(list(data), list(release.PAIRED))
        for key, view in data.items():
            root = twenty.EV if key == "primary" else twenty.EV / key
            compare = twenty.load(root / "comparison.json")
            self.assertFalse(view["preview"])
            for field, expected in compare.items():
                if field != "by_task":
                    self.assertEqual(view[field], expected)
            for case, row in zip(view["by_task"], compare["by_task"], strict=True):
                self.assertEqual(row, {k: case[k] for k in row})
                attempts = row["after"]
                rounds = case["rounds"]
                self.assertTrue(case["note"])
                self.assertEqual(
                    [r["round"] for r in rounds], list(range(1, attempts["edits"] + 1))
                )
                self.assertEqual(sum(r["ran"] for r in rounds), attempts["model_executions"])
                for entry in attempts["model_trials"] + attempts["refused"]:
                    shown = rounds[entry["round"] - 1]
                    self.assertEqual(shown["error"], entry["error"])
                    self.assertEqual(bool(shown["parts"]), "patch" in entry)
                self.assertEqual(
                    any(r["passed"] for r in rounds),
                    attempts["passed"] and attempts["origin"] == "model",
                )
