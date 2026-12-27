"""Bind the release rehearsal to the intended branch payload and terminal outcomes."""

import tempfile
from pathlib import Path
from shutil import copytree
import json
from unittest import TestCase

from scripts import aetheros_closeout as gate


class Rechecks(TestCase):
    def test_fresh_receipts_prove_rollback_and_keep_synthetic_results_separate(self):
        summary = gate.rechecks()
        self.assertEqual(summary["known_defects"], 2)
        self.assertEqual(summary["fresh_rehearsals"], 3)
        self.assertEqual(summary["synthetic_rehearsals"], 1)
        self.assertEqual(summary["rejected_rehearsals"], 1)

    def test_reject_old_receipt_changed_workspace_and_altered_rule_example(self):
        with tempfile.TemporaryDirectory() as folder:
            root = copytree(gate.PROOF, Path(folder) / "copy")
            for file in ("humanize", "python-dotenv-tree", "stock-replay", "blocked"):
                with self.subTest(file=file):
                    path = root / (file + ".json")
                    original = path.read_bytes()
                    data = json.loads(original)
                    if file == "humanize":
                        data = gate.load(gate.DELIVERIES / file / "replay.json")
                    elif file == "blocked":
                        data["export"] = "ready"
                    elif file.endswith("-tree"):
                        data["after"]["dirty"] -= 1
                    else:
                        data["restored"] = "0" * 64
                    path.write_text(json.dumps(data))
                    with self.assertRaises(ValueError):
                        gate.rechecks(root)
                    path.write_bytes(original)

    def test_bad_scripted_results_cannot_create_human_data(self):
        report = gate.load(gate.rc.BASE / "trial/check.json")
        self.assertEqual(gate.scripted(report), 6)
        for bad in [
            dict(report, participants=3),
            dict(report, model_calls=1),
            dict(report, orders=["BA"] * 3),
            dict(report, checks=report["checks"][:-1]),
        ]:
            with self.assertRaises(ValueError):
                gate.scripted(bad)
        with tempfile.TemporaryDirectory() as folder:
            root = copytree(gate.PROOF, Path(folder) / "copy")
            path = root / "inventory.json"
            data = gate.load(path)
            data["participants"] = 1
            path.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                gate.rechecks(root)
