"""Counts across experiments must stay comparable, including abstentions and rule fallbacks."""

from copy import deepcopy
from unittest import TestCase

from aetheros.history import twenty, twenty_audit as stats


class Metrics(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old = twenty.legacy()
        cls.m = cls.old.recount["metrics"]

    def test_no_claim_of_new_tasks_when_both_inputs_are_the_same(self):
        result = stats.delta(self.m, self.m)
        self.assertEqual(result["retained"], ["E09", "E11"])
        self.assertEqual(result["gains"], [])
        self.assertEqual(result["losses"], [])
        self.assertEqual(result["execution_delta_pp"], 0)
        self.assertFalse(result["goals"]["majority_executable"])
        self.assertFalse(result["goals"]["seven_tasks"])
        self.assertTrue(result["goals"]["no_regression"])

    def test_comparison_retains_its_experiment_name_when_checking_location_fields(self):
        plan = twenty.load(twenty.EV / "plan.json")
        batch = twenty.load(twenty.EV / "primary/frozen.json")
        report = twenty.load(twenty.EV / "primary/report.json")
        published = twenty.load(twenty.EV / "comparison.json")
        search = {r["task"]: r["search"] for r in published["by_task"]}
        computed = stats.comparison(self.old, plan, batch, report, search)
        self.assertEqual(computed["group"], "primary")
        self.assertEqual(computed, published)
        with self.assertRaisesRegex(ValueError, "incorrect input"):
            stats.paired_results(self.old, plan, batch, report, search, "compact")

    def test_gains_do_not_mask_lost_passes(self):
        m = deepcopy(self.m)
        m.update(
            direct=["E03", "E05", "E11"],
            fallback=[],
            edits=14,
            model_executions=7,
            model_tasks=["E01", "E02", "E03", "E04", "E05", "E06", "E11"],
        )
        m["independent"]["agent"] = 3
        d = stats.delta(self.m, m)
        self.assertEqual(d["gains"], ["E03", "E05"])
        self.assertEqual(d["losses"], ["E09"])
        self.assertEqual(d["execution_delta_pp"], 33.87)
        self.assertEqual(d["success_delta_pp"], 8.33)
        self.assertFalse(d["goals"]["no_regression"])
        self.assertTrue(d["goals"]["seven_tasks"] and d["goals"]["majority_executable"])

    def test_diagnostics_cannot_replace_the_denominator(self):
        for key, value in (
            ("tasks", 2),
            ("edits", 1),
            ("model_tasks", ["E01", "E01"]),
            ("direct", ["E11", "E09"]),
            ("fallback", []),
        ):
            with self.assertRaises(ValueError):
                stats.delta(self.m, {**self.m, key: value})

    def test_executions_and_static_failures_are_disjoint(self):
        results = stats.cases(self.old.frozen, self.old.recount)
        self.assertEqual(list(results), list(self.old.frozen["records"]))
        self.assertEqual(sum(v["edits"] for v in results.values()), 31)
        self.assertEqual(sum(v["model_executions"] for v in results.values()), 5)
        self.assertEqual(sum(len(v["refused"]) for v in results.values()), 26)
        self.assertEqual(sum(v["rule_executions"] for v in results.values()), 40)
        self.assertEqual(results["E08"]["outcome"], "not_located")
        self.assertEqual(results["E02"]["outcome"], "wrong_location")
        self.assertEqual(results["E09"]["origin"], "grammar")
        self.assertEqual(results["E11"]["origin"], "model")
        self.assertFalse(results["E05"]["passed"])
        self.assertTrue(results["E05"]["model_trials"][0]["failed"])
        self.assertEqual(sum(v["ms"] for v in results.values()), 1457817)
        self.assertEqual(
            sum(v["input_tokens"] + v["output_tokens"] for v in results.values()), 37453
        )

    def test_zero_executions_still_report_the_full_denominator(self):
        none = deepcopy(self.m)
        none.update(model_tasks=[], model_executions=0, direct=[], fallback=[])
        none["independent"]["agent"] = 0
        record = stats.delta(self.m, none)
        self.assertEqual(record["execution_delta_pp"], -16.13)
        self.assertEqual(record["losses"], ["E09", "E11"])
        self.assertFalse(any(record["goals"].values()))

    def test_a_sandbox_launch_that_raises_is_not_a_clean_execution(self):
        rows = stats.cases(self.old.frozen, self.old.recount)
        self.assertEqual(rows["E05"]["model_trials"][0]["exceptions"], ["AttributeError"])
        self.assertEqual(rows["E11"]["model_trials"][0]["exceptions"], [])
        measured = stats.quality(rows)
        self.assertEqual(measured["executed"], 5)
        self.assertEqual(measured["error_free"], 4)
        self.assertEqual(measured["error_free_tasks"], ["E04", "E06", "E11"])
        self.assertEqual(measured["error_free_pct"], 12.9)
        self.assertEqual(measured["no_execution"], 26)
        self.assertEqual(measured["public_model_pass"], 1)
        self.assertEqual(measured["exceptional"], 1)
        self.assertEqual(measured["incomplete"], 0)
        self.assertEqual(measured["after_runtime_failure"], [])
