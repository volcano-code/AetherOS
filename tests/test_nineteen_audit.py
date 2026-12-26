"""Recompute the R4-18 denominator from its sealed evidence without a runtime or a model."""

from copy import deepcopy
from unittest import TestCase

from aetheros.history import nineteen_audit as ledger
from aetheros.history.admit_runner import fingerprint
from scripts import aetheros_eighteen


class Denominators(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.batch = aetheros_eighteen.validate_artifacts()
        cls.record = ledger.recount(*cls.batch)

    def test_every_request_has_one_outcome_and_rules_do_not_count_as_edits(self):
        m = self.record["metrics"]
        self.assertEqual(m["calls"], 42)
        self.assertEqual((m["diagnostics"], m["edits"]), (11, 31))
        self.assertEqual(m["tokens"], 37453)
        self.assertEqual(m["model_ms"], 1457817)
        self.assertEqual(m["before_execution"], 26)
        self.assertEqual(m["model_executions"], 5)
        self.assertEqual(m["model_tasks"], ["E04", "E05", "E06", "E11"])
        self.assertEqual(m["failed_execution_tasks"], ["E04", "E05", "E06"])
        self.assertEqual(m["recovered"], [])
        self.assertEqual(m["rule_executions"], 40)
        self.assertEqual((m["direct"], m["fallback"]), (["E11"], ["E09"]))
        self.assertEqual(m["independent"], {"pure": 1, "rules": 1, "agent": 2})
        self.assertEqual(m["public"], {"pure": 2, "rules": 2, "agent": 3})
        self.assertEqual(m["executions"], {"pure": 44, "rules": 50, "agent": 45})
        self.assertEqual(m["located"], {"pure": 9, "rules": 10, "agent": 10})
        self.assertEqual(m["delta_pp"], 8.33)

    def test_ledger_attributes_failures_and_wrong_locations_without_losing_e08(self):
        rows = self.record["rows"]
        self.assertEqual(len(rows), 36)
        by_task = {r["task"]: r for r in rows if r["arm"] == "agent"}
        self.assertEqual(by_task["E08"]["events"], [])
        self.assertEqual(by_task["E08"]["outcome"], "not_located")
        self.assertEqual(by_task["E02"]["outcome"], "wrong_location")
        self.assertEqual(by_task["E07"]["outcome"], "hidden_failed")
        e4 = by_task["E04"]["events"][:4]
        self.assertEqual([x["round"] for x in e4], [0, 1, 2, 3])
        self.assertEqual(
            [x["error"] for x in e4], [None, "wrong_result", "output_truncated", "output_truncated"]
        )
        self.assertEqual([x["executed"] for x in e4], [False, True, False, False])
        self.assertEqual(by_task["E11"]["events"][-1]["origin"], "model")
        self.assertEqual(by_task["E09"]["events"][-1]["origin"], "grammar")
        self.assertNotIn("response", str(rows))

    def test_changed_missing_duplicated_reordered_substituted_receipts_are_rejected(self):
        for change in ("changed", "missing", "duplicated", "reordered", "substituted"):
            plan, frozen, report = deepcopy(self.batch)
            turns = frozen["records"]["E06"]["audit"]["arms"]["agent"]["turns"]
            if change == "changed":
                turns[0]["usage"]["total_tokens"] += 1
            elif change == "missing":
                turns.pop()
            elif change == "duplicated":
                turns[1] = turns[0]
            elif change == "reordered":
                turns.reverse()
            else:
                turns[0]["response"] = "{}"
                turns[0]["sha256"] = fingerprint(
                    {k: v for k, v in turns[0].items() if k != "sha256"}
                )
            report["seal"] = fingerprint(frozen)
            with self.subTest(change=change), self.assertRaises(ValueError):
                ledger.recount(plan, frozen, report)

    def test_same_retrieval_wins_are_paired_and_report_controlled_driver_scope(self):
        dev = ledger.development(self.batch[0])
        view = ledger.check(dev, self.record, *self.batch)
        paired = view["paired"]
        self.assertEqual(paired["agent_only"], ["E11"])
        self.assertEqual(paired["rules_only"], [])
        self.assertEqual(paired["both"], ["E09"])
        self.assertEqual(len(paired["neither"]), 10)
        self.assertEqual(sorted(sum(paired.values(), [])), list(ledger.baseline.CASES))
        repos = view["by_repository"]
        self.assertEqual(sorted(r["tasks"] for r in repos.values()), [1, 2, 3, 6])
        self.assertEqual(repos["ComfyUI"], dict(tasks=6, pure=1, rules=1, agent=2))
        self.assertEqual(sum(r["agent"] for r in repos.values()), 2)
        self.assertEqual(view["controlled_drivers"], 12)
        self.assertEqual(len(view["drivers_with_globals"]), 11)
        self.assertTrue({"E09", "E11"} <= set(view["drivers_with_globals"]))
        self.assertEqual(view["edit_execution_percent"], 16.13)

    def test_rule_success_after_static_rejection_is_not_a_post_execution_recovery(self):
        dev = ledger.development(self.batch[0])
        retries = ledger.check(dev, self.record, *self.batch)["after_first_failed_execution"]
        self.assertEqual(retries["failed"], ["E04", "E05", "E06"])
        self.assertEqual(retries["remaining_edits"], {"E04": 2, "E05": 2, "E06": 1})
        self.assertEqual(retries["executed_another_model_patch"], ["E06"])
        self.assertEqual(retries["model_recovered"], [])
        self.assertEqual(retries["rule_recovered"], [])
        self.assertEqual(self.record["metrics"]["fallback"], ["E09"])

    def test_changed_held_out_results_and_swapped_controls_are_not_accepted(self):
        plan, frozen, report = deepcopy(self.batch)
        report["grades"]["E09"]["arms"]["agent"]["observations"][0] = ["value", 1]
        with self.assertRaises(ValueError):
            ledger.recount(plan, frozen, report)
        plan, frozen, report = deepcopy(self.batch)
        c = plan["controls"]["E09"]
        c["public"][0], c["hidden"][0] = c["hidden"][0], c["public"][0]
        with self.assertRaises(ValueError):
            ledger.recount(plan, frozen, report)

    def test_development_freeze_binds_inputs_and_separates_hidden_rows(self):
        dev = ledger.development(self.batch[0])
        self.assertEqual(dev["role"], "development_only")
        self.assertEqual([c["id"] for c in dev["cases"]], [f"E{i:02}" for i in range(1, 13)])
        self.assertEqual(sum(x["public_count"] for x in dev["cases"]), 33)
        self.assertEqual(sum(x["hidden_count"] for x in dev["cases"]), 102)
        self.assertNotIn("expected", str(dev))
        self.assertNotIn("driver", str(dev))
        self.assertNotEqual(dev["cases"][0]["public_sha256"], dev["cases"][0]["hidden_sha256"])
        self.assertEqual(len({c["fixed"] for c in dev["cases"]}), 12)
        bad = deepcopy(dev)
        bad["cases"][0]["hidden_count"] = True
        with self.assertRaises(ValueError):
            ledger.check(bad, self.record, *self.batch)
        bad = deepcopy(self.record)
        bad["rows"][0]["events"].append(
            bad["rows"][0]["events"][0] if bad["rows"][0]["events"] else {}
        )
        bad["metrics"]["calls"] = 43
        with self.assertRaises(ValueError):
            ledger.check(dev, bad, *self.batch)
        ledger.check(dev, self.record, *self.batch)

    def test_full_replay_binds_unexecuted_requests_and_located_edits(self):
        from scripts import aetheros_nineteen as cli

        replay = cli.load(cli.EV / "replay.json")
        ledger.check_replay(replay, self.record)
        for problem in ("missing", "counts", "prompts", "patch", "source", "error"):
            bad = deepcopy(replay)
            decisions = bad["decisions"]
            if problem == "missing":
                decisions.pop("E08")
            if problem == "counts":
                decisions["E01"]["counts"]["edits"] -= 1
            if problem == "prompts":
                decisions["E03"]["prompts"].pop()
            if problem == "patch":
                decisions["E11"]["patch"] = "x"
            if problem == "source":
                decisions["E09"]["origin"] = "model"
            if problem == "error":
                decisions["E04"]["errors"].pop()
            with self.subTest(problem=problem), self.assertRaises(ValueError):
                ledger.check_replay(bad, self.record)
