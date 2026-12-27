"""Offline preservation of the scripted approvals and four real isolated executions."""

from pathlib import Path
import unittest
from uuid import UUID

from aetheros.history.twenty import load


class Integration(unittest.TestCase):
    def test_explicit_test_reviewer_restarted_with_real_native_receipts(self):
        d = load(Path(__file__).resolve().parents[1] / "docs/evidence/r4-22/cycle.json")
        self.assertEqual((d["repo"], d["encoder"], d["model"]), ("synthetic", "fixture", "fixture"))
        self.assertTrue(d["restart"] and d["original_untouched"])
        self.assertEqual(d["conflicts"], 3)
        a, b = d["proposals"]
        self.assertEqual([a["status"], b["status"]], ["superseded", "passed"])
        self.assertEqual((a["round"], b["round"]), (1, 2))
        self.assertEqual(a["id"], b["parent"])
        self.assertEqual(a["receipt"], b["uses"])
        for key in ("binding", "id", "receipt", "diff"):
            self.assertNotEqual(a[key], b[key])
        runs = [j[k] for j in (a, b) for k in ("before", "after")]
        self.assertEqual([r["failed"] for r in runs], [1, 1, 1, 0])
        self.assertEqual(len({UUID(r["run"]) for r in runs}), 4)
        self.assertEqual(len({r["source"] for r in runs}), 3)
        for r in runs:
            self.assertTrue(r["cleaned"] and r["exited"])
            self.assertEqual(r["status"], "completed")
            self.assertEqual([r["total"], r["skipped"]], [1, 0])
            for k in ("backend", "image", "environment", "suite", "pytest"):
                self.assertEqual(r[k], runs[0][k])
