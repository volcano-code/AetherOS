"""Keep disclosed postmortems separate from new blind trials."""

from copy import deepcopy
from unittest import TestCase

from scripts import aetheros_causal_followup as study


class AdditionalTools(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, _, cls.batch = study.inputs()
        cls.answer = study.trial.read(study.trial.EV / "controls.json")
        cls.raw = study.trial.read(study.FILE)

    def test_all_seven_unresolved_edits_and_genuine_counterexamples(self):
        report = study.summarize(self.batch, self.answer, self.raw)
        self.assertEqual(len(report), 7)
        self.assertEqual([k for k, v in report.items() if v["status"] == "passed"], ["F02", "F03"])
        self.assertEqual(report["F09"]["passed"], 7)
        self.assertEqual(report["F09"]["status"], "hidden_failed")
        self.assertEqual(report["F02"]["upstream"], "failed")
        self.assertNotIn("F04", report)
        self.assertEqual(sum(r["probes"] for r in report.values()), 2)
        self.assertEqual(study.fingerprint(self.raw), study.SEAL)

    def test_omission_changed_origin_movement_or_substitution_is_rejected(self):
        for change in ("order", "digest", "origin", "signal", "result"):
            data = deepcopy(self.raw)
            pair = data["records"]["F09"]
            row = pair["arms"][study.ARM]["attempts"][0]
            if change == "order":
                del data["records"]["F05"]
            if change == "digest":
                pair["previous"] = "0" * 64
            if change == "origin":
                row["origin"] = "written"
            if change == "signal":
                pair["diagnosis"]["probes"][0]["new_error_at"] = "A:7"
            if change == "result":
                pair["calls"][-1]["observed"][0]["value"] = ["value", False]
            with self.subTest(change=change), self.assertRaises(ValueError):
                study.summarize(self.batch, self.answer, data)

    def test_real_cli_evidence_tied_to_identical_disclosed_diff(self):
        notes = study.number_demo(self.data, self.raw)
        self.assertIn("第 4 轮规则生成", " ".join(notes))
        self.assertIn("A:8", " ".join(notes))
        self.assertNotIn("letter", " ".join(notes))
        other = deepcopy(self.raw)
        other["records"]["F09"]["diff"] += " "
        with self.assertRaises(ValueError):
            study.number_demo(self.data, other)
