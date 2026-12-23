"""Tamper checks for supplemental results. No model, Docker or upstream checkout."""
from copy import deepcopy
from hashlib import sha256
import json
import unittest

from aetheros.history import followup as study, study_v4 as original
from aetheros.workbench import repair_runs
from scripts import aetheros_bundle_repairs as bundle


class FollowUpTests(unittest.TestCase):
    def setUp(self):
        folder = original.PUBLIC / "review"
        self.plan, self.frozen, self.report = [
            original._read(folder / f"{k}.json") for k in ("plan", "frozen", "report")]
        self.batch = sha256((folder / "frozen.json").read_bytes()).hexdigest()

    def score(self):
        return study.score(self.plan, self.frozen, self.batch, self.report["grades"])

    def test_reuse_does_not_charge_the_same_calls_twice(self):
        self.assertEqual(self.score(), self.report)
        calls = self.report["summary"]
        self.assertEqual(calls["attempts"], 1)
        self.assertEqual(calls["confirmed"], 1)
        self.assertEqual(calls["known_tokens"], 717)
        self.assertEqual(calls["encoding_ms"], 0)
        self.assertEqual(calls["executed_feedback"], 0)
        self.assertEqual((calls["first_passed"], calls["passed"]), (3, 4))

    def test_grade_binds_frozen_tree_and_distinct_runs(self):
        for field in ("tree", "duplicated", "grant", "time", "control", "order"):
            with self.subTest(field=field):
                self.setUp()
                g = self.report["grades"][0]
                if field == "tree":
                    g["tree"] = "a"*40
                elif field == "duplicated":
                    g["clean"] = deepcopy(g["after"])
                elif field == "grant":
                    self.batch = "2"*64
                elif field == "time":
                    self.frozen["rows"][0]["clocks"][-1] = -1
                elif field == "control":
                    self.plan["controls"]["Q1"]["public"]["fixed"]["matched"] -= 1
                else:
                    self.frozen["rows"].reverse()
                with self.assertRaises(ValueError):
                    self.score()

    def test_commit_and_bundled_projection_agree(self):
        self.assertEqual(bundle.build(), json.loads(repair_runs._read()))
        data = repair_runs.replay()
        self.assertEqual(set(data["reserve"]), {"K1", "K2"})
        self.assertEqual(set(data["review"]), {"Q1", "Q2", "Q3", "Q4"})
        self.assertTrue(data["synthetic"] and data["fault"])
        self.assertNotIn("reserve", repair_runs.replay(recount=True))
        row = data["totals"]["B"]
        self.assertEqual((row["passed"], row["total"], row["tokens"]), (0, 4, 15240))
