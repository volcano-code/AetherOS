"""Guard the separate compact experiment against relabelled batches or moved goalposts."""

from copy import deepcopy
from unittest import TestCase

from aetheros.history import compact_trial as trial, twenty
from aetheros.history.admit_runner import fingerprint


class Protocol(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old = twenty.legacy()
        cls.original = twenty.load(twenty.EV / "plan.json")
        cls.plan = trial.register(cls.old)

    def test_pin_the_frozen_parent_without_reusing_its_experiment(self):
        p = self.plan
        self.assertEqual(p["scope"], "compact")
        self.assertEqual(p["primary_plan"], fingerprint(self.original))
        self.assertEqual(p["cases"], self.original["primary"])
        self.assertEqual(p["limits"], dict(self.original["limits"], version="R4-20.1"))
        self.assertNotEqual(p["protocol"], self.original["protocol"])
        self.assertEqual(p["profile"], self.original["profile"])
        self.assertEqual(p["version"], self.original["version"])
        for key in (
            "workbench/compact_agent",
            "workbench/compact_edit",
            "history/compact_trial",
            "history/twenty_audit",
        ):
            self.assertIn(key, p["sources"])
        for field in p:
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "registration"):
                trial.validate(self.old, dict(p, **{field: None}))

    def test_no_relabelled_first_batch_no_selective_subset_and_no_leftover_turns(self):
        batch = dict(self.old.frozen, plan=fingerprint(self.plan), scope="compact")
        for override in (
            dict(scope="primary"),
            dict(records={}),
            dict(session={**batch["session"], "exited": False}),
        ):
            with self.subTest(field=list(override)), self.assertRaises(ValueError):
                trial.seal(self.old, self.plan, {**batch, **override})
        with self.assertRaisesRegex(ValueError, "policy"):
            trial.seal(self.old, self.plan, batch)
        with self.assertRaisesRegex(ValueError, "wrong registration|broken batch seal"):
            twenty.seal(self.original, batch, "primary")
        row = deepcopy(batch["records"]["E01"])
        row["audit"]["arms"]["agent"]["turns"].extend([{}] * 6)
        with self.assertRaisesRegex(ValueError, "policy|budget"):
            trial.check_record(self.old, "E01", row, set())

    def test_default_requires_all_criteria_without_rounding(self):
        old = self.old.recount["metrics"]
        before = dict(current=old, runtime=dict(after=dict(error_free=4)))
        scores = dict(
            old,
            model_tasks=list(self.plan["cases"][:7]) + ["E11"],
            edits=20,
            model_executions=10,
            direct=["E01", "E11"],
            independent={**old["independent"], "agent": 3},
        )

        def gates(metrics, clean=5, smoke=True):
            return trial.decision(
                old,
                before,
                dict(current=metrics, runtime=dict(after=dict(error_free=clean))),
                smoke,
            )

        accepted = gates(scores)
        self.assertTrue(accepted["promote"])
        for patch in (
            dict(model_tasks=["E01", "E11"]),
            dict(model_executions=9),
            dict(fallback=["E02"]),
            dict(direct=["E11"], independent=old["independent"]),
        ):
            with self.subTest(patch=patch):
                self.assertFalse(gates({**scores, **patch})["promote"])
        self.assertFalse(gates(scores, clean=2)["promote"])
        self.assertFalse(gates(scores, smoke=False)["promote"])
        before["current"] = dict(
            scores, direct=["E01", "E02", "E11"], independent={**scores["independent"], "agent": 4}
        )
        self.assertFalse(gates(scores)["promote"])
        before["current"] = old
        with self.assertRaises(ValueError):
            gates(dict(scores, edits=0))
