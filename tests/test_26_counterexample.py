"""The rejected humanize patch must reproduce its failure and remain unexportable."""

from copy import deepcopy
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4


class Counterexample(TestCase):
    def setUp(self):
        from scripts import aetheros_rejected_delivery

        self.cli = aetheros_rejected_delivery
        row = json.loads(Path("docs/evidence/r4-23/record.json").read_bytes())["controls"][
            "blocked"
        ]
        self.recorded = {
            stage: {side: entry[side] for side in ("before", "after")}
            for stage, entry in row["job"]["checks"].items()
        }
        self.sample = deepcopy(self.recorded)
        for stage in self.sample.values():
            for part in stage.values():
                part["run"] = str(uuid4())

    def test_only_fresh_matching_runs_can_confirm_rejection(self):
        self.assertEqual(self.cli.verify(self.sample), {"public": 1, "independent": 7, "failed": 1})
        with self.assertRaises(ValueError):
            self.cli.verify(self.recorded)
        for key, value in [
            ("skipped", 1),
            ("failed", 0),
            ("outcomes", "0" * 64),
            ("source", "0" * 64),
            ("run", self.sample["public"]["after"]["run"]),
        ]:
            changed = deepcopy(self.sample)
            changed["independent"]["after"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.cli.verify(changed)
        with self.assertRaises(ValueError):
            self.cli.verify({"public": self.sample["public"]})

    def test_only_expected_refusal_proves_blocked_export(self):
        for err in [None, ValueError("unrelated error")]:
            with (
                self.subTest(error=err),
                patch.object(self.cli.delivery_bundle, "export", side_effect=err),
                self.assertRaises(ValueError),
            ):
                self.cli.check_export(None, {}, {})
