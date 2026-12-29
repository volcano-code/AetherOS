"""Keep retrospective gains separate and receipts attributable to real attempts."""

from copy import deepcopy
from unittest import TestCase
from scripts import aetheros_causal_refine as study
from scripts import aetheros_causal_integrate as checks


class Attribution(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ledger, cls.labels, cls.group = checks.inputs()
        cls.data, _, _, cls.original = study.source()
        cls.saved = study.panel.read(study.CHECKS)

    def test_three_disclosed_examples_two_recoveries_and_only_one_written_patch(self):
        tasks = self.saved["tasks"]
        for name, count, after in (("adaptive_plus", 3, 2), ("rules_plus", 1, 1)):
            self.assertEqual(len(tasks), 10)
            self.assertEqual(sum(x[name]["passed"] for x in tasks.values()), count)
            self.assertEqual(sum(x[name]["after_failure"] for x in tasks.values()), after)
            self.assertFalse(any(x["arms"][name]["program"] for x in self.original.values()))
        rows = {
            k: x["adaptive_plus"]["row"]
            for k, x in self.ledger["records"].items()
            if x["adaptive_plus"]["row"]
        }
        self.assertEqual(
            {k: r["origin"] for k, r in rows.items()},
            {"F01": "rule", "F04": "rule", "F08": "written"},
        )
        self.assertTrue(all(x["turn"] is None for x in rows.values()))
        self.assertEqual(self.saved["native"]["totals"]["adaptive_plus"]["passed"], 1)

    def test_reject_missing_tasks_wrong_attribution_and_incomplete_execution(self):
        for change in (
            "missing",
            "inference",
            "role",
            "at",
            "step",
            "origin",
            "outcome",
            "trace",
            "budget",
            "envelope",
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                ledger = deepcopy(self.ledger)
                records = ledger["records"]
                first = records["F01"]["adaptive_plus"]
                if change == "missing":
                    del records["F05"]
                elif change == "inference":
                    first["row"]["turn"] = {}
                elif change == "origin":
                    first["row"]["origin"] = "written"
                elif change == "step":
                    first["row"]["basis"]["step"] = 0
                elif change == "role":
                    first["row"]["basis"]["role"] = "other"
                elif change == "at":
                    records["F08"]["adaptive_plus"]["row"]["at"] = "A:5"
                elif change == "outcome":
                    first["row"]["feedback"]["failed"] = [0]
                elif change == "trace":
                    first["calls"][0]["observed"].pop()
                elif change == "budget":
                    first["calls"] *= 2
                else:
                    ledger["cohort"] = "blind"
                study.validate(self.data, self.original, ledger)

    def test_unused_or_incomplete_held_results_fail(self):
        for extra in (False, True):
            observations = deepcopy(self.saved["observations"])
            if extra:
                observations["F02"] = {"adaptive_plus": [["value", 0]]}
            else:
                observations["F04"]["rules_plus"].pop()
            with self.assertRaises(ValueError):
                study.score(
                    self.ledger,
                    self.group,
                    self.labels,
                    observations,
                    self.saved["native"]["results"],
                )

    def test_package_origins_and_compatibility_are_visible(self):
        report = checks.replay({})
        self.assertEqual(len(report), 3)
        self.assertNotIn("upstream", report["F04"])
        for groups in report.values():
            for key, run in groups.items():
                self.assertEqual(run["candidate"], run["reference"])
                self.assertEqual(run["candidate"][1], [])
                if key != "upstream":
                    self.assertTrue(run["parent"][1])

    def test_package_runs_cannot_be_reused_or_relabeled(self):
        key = "F01"
        source = study.panel.read(checks.PATH)[key]
        for reason in ("collector", "run", "hash", "collection"):
            package = deepcopy(source)
            suites = package["suites"]
            examples = suites["examples"]["runs"]
            if reason == "collector":
                del suites["upstream"]["plan"]["excluded_version_filter"]
            elif reason == "run":
                examples["candidate"]["run"] = examples["parent"]["run"]
            elif reason == "hash":
                suites["examples"]["plan"]["tests"] = "e" * 64
            else:
                examples["candidate"]["collection"] = "e" * 64
            with self.subTest(reason=reason), self.assertRaises(ValueError):
                checks.summary(
                    package, self.labels["tasks"][key], self.labels["controls"][key], key, set()
                )
