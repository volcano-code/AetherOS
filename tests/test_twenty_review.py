"""Derive task-level engineering outcomes from evidence without counting diagnostic retries."""

from copy import deepcopy
from unittest import TestCase

from aetheros.history import twenty, twenty_review as review


class Attribution(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old = twenty.legacy()
        cls.report = twenty.load(twenty.EV / "primary/report.json")
        cls.compare = twenty.load(twenty.EV / "comparison.json")
        cls.info = review.attribution(cls.old, cls.report, cls.compare)

    def test_only_eligible_programs_are_graded(self):
        self.assertEqual(self.info["checked_tasks"], ["E05", "E07", "E09"])
        self.assertEqual(self.info["checked_inputs"], 29)
        self.assertEqual(self.info["independent_mismatches"], {"E07": 2})
        self.assertEqual(self.info["located_only"]["tasks"], 10)
        self.assertEqual(self.info["located_only"]["edits"], 29)
        self.assertEqual(self.info["located_only"]["executions"], 6)
        self.assertEqual(self.info["located_only"]["clean"], 2)
        self.assertEqual(self.info["located_only"]["passed"], 2)
        self.assertEqual(self.info["by_repo"]["ComfyUI"]["passed"], 1)
        self.assertEqual(self.info["by_repo"]["ComfyUI"]["direct"], 0)
        self.assertEqual(self.info["by_repo"]["AutoResearchClaw"]["direct"], 1)

    def test_aliases_do_not_mask_skipped_inputs_or_grading_mismatches(self):
        for k in ("E02", "E05", "E07", "E08"):
            r = deepcopy(self.report)
            observed = r["grades"][k]["arms"]["agent"]["observations"]
            if observed:
                observed.pop()
            else:
                observed.append(["value", True])
            with self.subTest(k=k), self.assertRaisesRegex(ValueError, "independent"):
                review.attribution(self.old, r, self.compare)
        for k in ("E05", "E07"):
            r = deepcopy(self.report)
            obs = r["grades"][k]["arms"]["agent"]["observations"]
            ctrl = self.old.plan["controls"][k]
            obs[:] = [ctrl["after"][i] for i in ctrl["hidden"]] if k == "E07" else [None] * len(obs)
            with self.assertRaisesRegex(ValueError, "independent"):
                review.attribution(self.old, r, self.compare)

    def test_nonpaired_rows_and_moved_diagnostics_are_rejected(self):
        for field, value in [("scope", "diagnostic"), ("seal", "bad")]:
            with self.assertRaises(ValueError):
                review.attribution(self.old, dict(self.report, **{field: value}), self.compare)
        c = deepcopy(self.compare)
        c["by_task"][-1] = c["by_task"][0]
        with self.assertRaises(ValueError):
            review.attribution(self.old, self.report, c)

    def test_rejection_budget_is_distinct_from_recovery_after_running_code(self):
        self.assertEqual(self.info["feedback"]["model_recovered_after_rejection"], ["E05"])
        self.assertFalse(self.info["feedback"]["model_recovered_after_execution"])
        self.assertEqual(self.info["feedback"]["retried_after_execution"], ["E01", "E03", "E07"])
        self.assertEqual(self.info["feedback"]["executed_again"], ["E01", "E03"])
        self.assertEqual(self.info["feedback"]["rule_after_failed_execution"], [])


class ReconciledCounts(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old = twenty.legacy()
        cls.compact = twenty.load(twenty.EV / "compact/comparison.json")

    def test_request_counts_include_failures_and_cannot_count_incomplete_returns(self):
        rows = review.funnel(self.compact, "after")
        self.assertEqual(rows["without_model"], ["E08"])
        self.assertEqual(
            rows["edits"],
            dict(
                requested=25,
                not_executed=15,
                incomplete=1,
                exceptional=1,
                wrong_value=4,
                public_pass=4,
            ),
        )
        self.assertEqual(rows["tasks"]["model_executed"], 8)
        self.assertEqual(rows["tasks"]["model_clean"], 6)
        self.assertEqual(rows["tasks"]["model_public"], 4)
        self.assertEqual(rows["tasks"]["system_public"], 5)
        self.assertEqual(rows["tasks"]["model_independent"], 4)
        self.assertEqual(rows["tasks"]["rule_independent"], 0)
        self.assertEqual(rows["tasks"]["system_independent"], 4)
        self.assertEqual(rows["incomplete"], ["E06"])
        self.assertEqual(rows["not_executed"], self.compact["current"]["not_executed"])

    def test_counts_balance_for_legacy_and_both_first_experiments(self):
        main = twenty.load(twenty.EV / "comparison.json")
        self.assertEqual(review.funnel(main, "before"), review.funnel(self.compact, "before"))
        for comparison in (main, self.compact):
            for key in ("before", "after"):
                counts = review.funnel(comparison, key)
                vals = counts["edits"].copy()
                self.assertEqual(vals.pop("requested"), sum(vals.values()))
                tasks = counts["tasks"]
                self.assertGreaterEqual(tasks["model_executed"], tasks["model_clean"])
                self.assertEqual(
                    tasks["system_independent"],
                    tasks["model_independent"] + tasks["rule_independent"],
                )

    def test_a_removed_or_duplicate_trial_is_not_a_failure_discount(self):
        for item in ("model_trials", "refused"):
            c = deepcopy(self.compact)
            row = c["by_task"][0]["after"]
            row[item].pop()
            with self.assertRaises(ValueError):
                review.funnel(c, "after")
        c = deepcopy(self.compact)
        c["by_task"][0]["after"]["refused"][0]["round"] = 1
        with self.assertRaises(ValueError):
            review.funnel(c, "after")
        with self.assertRaises(ValueError):
            review.funnel(self.compact, "diagnostic")
