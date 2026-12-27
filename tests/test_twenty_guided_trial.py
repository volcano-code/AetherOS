"""The last development group cannot borrow compact receipts, change controls or loosen a gate."""

from copy import deepcopy
from unittest import TestCase

from aetheros.history import compact_trial, guided_trial as guided, twenty
from aetheros.workbench import compact_agent, guided_agent


class GuidedTrial(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old = twenty.legacy()
        cls.short = twenty.load(compact_trial.EV / "comparison.json")
        cls.main = twenty.load(twenty.EV / "comparison.json")

    def test_predecessor_remains_pinned_and_changes_are_prompt_only(self):
        parent = twenty.load(compact_trial.EV / "plan.json")
        compact_trial.validate(self.old, parent)
        registration = guided.register(self.old)
        guided.validate(self.old, registration)
        self.assertEqual(registration["scope"], "guided")
        self.assertEqual(registration["compact_plan"], twenty.fingerprint(parent))
        self.assertEqual(
            registration["limits"], dict(parent["limits"], version=guided_agent.VERSION)
        )
        self.assertEqual(registration["cases"], parent["cases"])
        self.assertEqual(compact_agent.descriptor()["version"], "R4-20.1")
        self.assertEqual(compact_trial.SCOPE, "compact")
        self.assertEqual(compact_trial.compact_agent.VERSION, "R4-20.1")
        with self.assertRaises(ValueError):
            guided.validate(self.old, dict(registration, profile={"arm": "fake"}))

    def test_no_same_scope_or_model_label_aliases(self):
        reg = guided.register(self.old)
        frozen = twenty.load(compact_trial.EV / "frozen.json")
        with self.assertRaises(ValueError):
            guided.seal(self.old, reg, frozen)
        with self.assertRaises(ValueError):
            guided.seal(self.old, reg, dict(frozen, scope="guided", plan=twenty.fingerprint(reg)))

    def test_guided_grading_cannot_change_report_or_search_identity(self):
        reg = guided.register(self.old)
        before = twenty.load(compact_trial.EV / "frozen.json")
        report = twenty.load(compact_trial.EV / "report.json")
        search = {v["task"]: v["search"] for v in self.short["by_task"]}
        with self.assertRaises(ValueError):
            guided.comparison(self.old, reg, before, report, search)

    def test_global_gate_rejects_equal_count_with_different_solved_tasks_or_less_clean_returns(
        self,
    ):
        candidate = deepcopy(self.short)
        candidate["current"]["edits"] = 20

        def decision(smoke=True):
            return guided.decision(
                self.old.recount["metrics"], self.main, self.short, candidate, smoke
            )

        self.assertTrue(decision()["promote"])
        self.assertFalse(decision(False)["promote"])
        candidate["runtime"]["after"]["error_free"] = 6
        self.assertFalse(decision()["gates"]["clean_vs_compact"])
        candidate["runtime"]["after"]["error_free"] = 8
        candidate["current"]["direct"].remove("E12")
        candidate["current"]["direct"].append("E03")
        self.assertFalse(decision()["gates"]["retained_compact"])
        self.assertFalse(decision()["promote"])
