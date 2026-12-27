"""Recompute every published sample outcome without accessing the local model store."""

from copy import deepcopy
from pathlib import Path
import unittest


class Rehearsals(unittest.TestCase):
    def test_check_artifacts_and_challenge_binding(self):
        from aetheros.workbench import delivery_report as report

        folder = Path(__file__).resolve().parents[1] / "docs/evidence/r4-23"
        data = report.load(folder / "record.json")
        result = report.summarize(folder, data)
        self.assertEqual(result["repositories"], 2)
        self.assertEqual(result["deliveries"], 3)
        self.assertEqual(result["blocked"], 1)
        self.assertEqual(result["superseded"], 1)
        self.assertEqual(result["human_trials"], 0)
        for edit in (
            lambda r: r["cancel"].update(tokens=1),
            lambda r: r["timeout"]["after"].update(cleaned=False),
            lambda r: r["controls"]["blocked"]["job"].update(status="verified"),
            lambda r: r["controls"]["public_failure"].update(actor="model"),
            lambda r: r["deliveries"]["python-dotenv"].update(digest="0" * 64),
            lambda r: r["development"]["feedback2"]["actions"][2].update(turns=0),
        ):
            changed = deepcopy(data)
            edit(changed)
            with self.assertRaises(ValueError):
                report.summarize(folder, changed)
