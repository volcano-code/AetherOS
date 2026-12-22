"""Recompute the public pilot's test outcomes and reject changes in both repetitions."""

from copy import deepcopy
import json
import runpy
import unittest

from aetheros.history import pair_batch, pair_protocol as policy
from aetheros.history.snapshot import digest

ROOT = policy.ROOT / "docs/evidence/r4-05"
BATCH = "0b47d82c2a4f4269b7af826b98b60c4443e5fc873202a788d61ee05e17ca7a89"


class EvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.batch = policy.load_checked(ROOT / "pilot/frozen.json", BATCH)
        cls.report = json.loads((ROOT / "pilot/report.json").read_bytes())

    def test_no_formal_scores_and_complete_pilot_accounting(self):
        data = runpy.run_path(str(ROOT / "replay.py"))["check"](ROOT)
        self.assertEqual((data["formal_runs"], data["formal_score"]), (0, None))
        self.assertEqual((data["local_calls"], data["tokens"], data["paid_calls"]), (13, 5647, 0))
        self.assertEqual(data["isolated_runs"], 8)
        self.assertEqual(data["final"], self.report["rows"])
        self.assertEqual(self.report["batch_sha256"], BATCH)

    def test_frozen_code_images_prompts_and_admission(self):
        preflight = json.loads((ROOT / "preflight.json").read_bytes())
        approved = preflight["plan_sha256"]
        plan = policy.check(ROOT / "protocol.json", approved)
        self.assertEqual([s["id"] for s in preflight["ready"]["tasks"]],
                         [s["case"] for s in plan["tasks"]])
        self.assertEqual(len(plan["schedule"]), 10)
        self.assertEqual(len(preflight["ready"]["images"]), 5)
        self.assertEqual(plan["limits"]["paid_calls"], 0)
        for name, expected in self.batch["policy"]["source_sha256"].items():
            self.assertEqual(digest((policy.ROOT / (name.replace(".", "/") + ".py")).read_bytes()),
                             expected)
        self.assertEqual(self.batch["policy"]["prompts"], list(plan["prompts"].values()))

    def test_independent_receipts_must_agree_after_reapplication(self):
        scored = pair_batch.score(self.batch, BATCH, self.report["grades"], True)
        self.assertEqual(scored["summary"], self.report["summary"])
        for kind in ("backend_digest", "collection_sha256", "observed_sha256", "revision",
                     "run_id", "matched"):
            grades = deepcopy(self.report["grades"])
            receipt = grades[0]["receipt"]
            if kind == "run_id":
                receipt["clean"][0][kind] = receipt["after"][0][kind]
            elif kind == "matched":
                receipt["after"][0][kind] = 19
            elif kind == "observed_sha256":
                receipt["clean"][0][kind] = "a"*64
            else:
                for phase in ("after", "clean"):
                    receipt[phase][0][kind] = "altered"
            with self.subTest(field=kind), self.assertRaises(ValueError):
                pair_batch.score(self.batch, BATCH, grades, True)
