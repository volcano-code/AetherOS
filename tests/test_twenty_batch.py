"""A new comparison may change edit proposals, never the controls or the cohort."""

from copy import deepcopy
from unittest import TestCase

from aetheros.history import twenty, nineteen_audit
from aetheros.history.admit_runner import fingerprint


class Registration(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original = twenty.legacy()
        cls.plan = twenty.register(cls.original)

    def test_same_development_only_and_missed_targets_are_separate(self):
        p = self.plan
        self.assertEqual(p["baseline"], nineteen_audit.BATCH)
        self.assertEqual(len(p["primary"]), 12)
        self.assertEqual(p["diagnostic"], ["E02", "E08"])
        self.assertEqual(
            p["limits"],
            dict(
                version="R4-20", probes=8, executions=6, diagnostics=1, edits=3, output_tokens=384
            ),
        )
        self.assertIn("workbench/expression_edit", p["sources"])
        self.assertEqual((p["public"], p["held_out"]), (33, 102))

    def test_all_registered_bytes_and_budgets_required(self):
        twenty.validate(self.plan, self.original)
        for key in (
            "primary",
            "limits",
            "baseline",
            "development",
            "diagnostic",
            "sources",
            "protocol",
        ):
            p = deepcopy(self.plan)
            p[key] = None
            with self.assertRaisesRegex(ValueError, "registration drift"):
                twenty.validate(p, self.original)

    def test_pre_edit_conditions_ignore_only_proof_nonce_and_wall_clock(self):
        old = self.original.frozen["records"]["E11"]
        current = deepcopy(old)
        current["audit"]["location"]["search"]["encoder"]["encode_ms"] = 12345
        for arm in ("pure", "rules"):
            current["audit"]["arms"][arm].update(
                proofs={}, events=[], alias_grounded=False, decision={}
            )
        self.assertEqual(
            fingerprint(twenty.conditions(current)), fingerprint(twenty.conditions(old))
        )
        for loc in [("location", "choice"), ("pure_location", "choice")]:
            bad = deepcopy(current)
            bad["audit"][loc[0]][loc[1]] = "moved"
            self.assertNotEqual(twenty.conditions(bad), twenty.conditions(old))
        for arm in ("pure", "rules"):
            bad = deepcopy(current)
            bad["audit"]["arms"][arm]["status"] = "other"
            self.assertNotEqual(twenty.conditions(bad), twenty.conditions(old))
        current["audit"]["arms"]["agent"]["turns"][0]["request_sha256"] = "other"
        self.assertNotEqual(twenty.conditions(current), twenty.conditions(old))

    def test_cannot_relabel_old_run_or_use_incomplete_diagnostic_as_primary(self):
        old = self.original.frozen
        with self.assertRaises(ValueError):
            twenty.seal(self.plan, old, "primary")
        batch = dict(
            old,
            scope="diagnostic",
            plan=fingerprint(self.plan),
            records={k: old["records"][k] for k in self.plan["diagnostic"]},
        )
        with self.assertRaises(ValueError):
            twenty.seal(self.plan, batch, "primary")
        batch["session"] = {**batch["session"], "removed": False}
        with self.assertRaises(ValueError):
            twenty.seal(self.plan, batch, "diagnostic")
