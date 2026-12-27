"""Anchor the five matched treatments, their provenance and adjudication."""

from copy import deepcopy
import unittest

from aetheros.history.admit_runner import fingerprint
from aetheros.history import study_score as scoring, study_protocol as protocol
from aetheros.history.twenty import load


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.plan, cls.frozen, cls.doc = [
            load(protocol.EV / (name + ".json")) for name in ("public", "plan", "frozen", "report")
        ]

    def test_seal_is_the_pre_grade_ledger_and_full_development_cohort(self):
        doc = self.doc
        self.assertEqual(
            doc["seal"], "5e06f52d61c0ee94b4f919dee7d4dbeef19ca1bcdca9947def105088c1417c1f"
        )
        self.assertEqual(
            scoring.dev_verification(self.data, self.plan, self.frozen, doc), fingerprint(doc)
        )
        self.assertEqual((doc["hidden"], doc["tasks"]), (102, 12))
        self.assertEqual(len(self.plan["arms"]), 5)
        self.assertEqual(
            [doc["metrics"][n]["requests"] for n in self.plan["arms"]], [0, 0, 40, 34, 29]
        )
        self.assertEqual(sum(r["public"] for r in doc["rows"].values()), 33)
        with self.assertRaises(ValueError):
            scoring.explain(self.frozen, doc, "F01")
        for k in self.plan["tasks"]:
            item = scoring.explain(self.frozen, doc, k)
            self.assertEqual(item["task"], k)
            self.assertEqual(
                sum(v["tokens"] for v in item["agent"]),
                doc["rows"][k]["arms"]["agent"]["total_tokens"],
            )

    def test_neither_table_edits_nor_missing_grades_can_raise_the_reported_score(self):
        altered = deepcopy(self.doc)
        altered["metrics"]["agent"]["independent"] += 1
        removed = deepcopy(self.doc)
        removed["grades"]["E04"]["arms"]["agent"]["observations"].clear()
        for changed in (altered, removed):
            with self.assertRaises(ValueError):
                scoring.dev_verification(self.data, self.plan, self.frozen, changed)

    def test_four_recoveries_are_all_constrained_and_old_successes_survive(self):
        self.assertEqual(
            fingerprint(self.doc),
            "0af6d7944a0bf44d4dde0518add06e55ee49e9b00b8df4a35060bb54a11996be",
        )
        metrics = self.doc["metrics"]
        self.assertEqual([metrics[k]["independent"] for k in self.plan["arms"]], [1, 1, 3, 5, 10])
        self.assertEqual(self.doc["historical"]["lost"], [])
        self.assertEqual(self.doc["paired"]["agent_rules"]["net"], 9)
        agent = metrics["agent"]
        self.assertEqual(
            [
                agent[k]
                for k in (
                    "first_failed",
                    "remaining",
                    "recovered",
                    "rule_recovery",
                    "constrained_recovery",
                )
            ],
            [4, 4, 4, 0, 4],
        )
        self.assertEqual(
            [
                agent[k]
                for k in (
                    "edit_requests",
                    "model_executions",
                    "static_rejects",
                    "executed_tasks",
                    "total_tokens",
                )
            ],
            [18, 14, 4, 10, 11579],
        )
        rows = self.doc["rows"]
        self.assertEqual(
            [k for k, v in rows.items() if v["arms"]["agent"]["recovered"]],
            ["E01", "E03", "E06", "E07"],
        )
        self.assertEqual(rows["E07"]["arms"]["guided"]["status"], "hidden_failed")
        self.assertEqual(rows["E10"]["arms"]["agent"]["failure"], "no_progress")
        self.assertEqual(rows["E02"]["arms"]["agent"]["failure"], "ambiguous")
