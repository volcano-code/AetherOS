"""Only public pairs or synthetic snapshots. No external service or private inputs."""

import json
import unittest
from unittest.mock import patch

from scripts.ci import ablation_worker as worker, paired_worker as base


def pair():
    files = {"src/task.py": "pass", "src/enum.py": "MODE = 1\nFLAG = 4"}
    return [dict(query=q, files=files, target="src/task.py") for q in ("which mode", "which flag")]


class AblationWorkerTests(unittest.TestCase):
    def setUp(self):
        self.batches = []

    def embed(self, texts):
        self.batches.append(texts)
        return [[0., 1.] for _ in texts]

    def test_full_rotation_but_only_one_pass_on_final_pairs(self):
        data = worker.measure(pair(), worker.ALL, self.embed)
        self.assertEqual(len(self.batches), 1 + 2 * 4 * 6)
        self.assertEqual(len(data["indices"]), 1)
        for slot in data["slots"]:
            self.assertEqual(list(slot), list("SLFDHPE"))
            self.assertTrue(all(len(row["ns"]) == 6 for row in slot.values()))
        for name in "LFDHPE":
            self.batches.clear()
            dense = name in "DHPE"
            with patch.object(base, "_query", side_effect=AssertionError):
                data = worker.measure(pair(), "S" + name, self.embed if dense else None)
            self.assertEqual(len(self.batches), 3 if dense else 0)
            self.assertEqual(set(data), {"rankings"})
            for row in data["rankings"]:
                self.assertEqual(set(row), {"S", name})
                self.assertNotIn("ns", json.dumps(list(row[name])))
                self.assertEqual(row[name]["digest"], base.digest(row[name]["candidates"]))

    def test_invalid_plan_projection_or_model_is_blocked(self):
        for methods in ("", "DS", "SHD", "SS", "S", "SPX", "SDE"):
            with self.assertRaises(ValueError):
                worker.measure(pair(), methods, self.embed)
        for field in ("category", "why", "gold", "id"):
            batch = pair()
            batch[-1][field] = "no"
            with self.assertRaises(ValueError):
                worker.measure(batch, "SD", self.embed)
        for methods, embed in (("SD", None), ("SL", self.embed)):
            with self.assertRaises(ValueError):
                worker.measure(pair(), methods, embed)
        self.assertFalse(self.batches)

    def test_index_failure_and_search_failure_are_not_retried(self):
        for at_index, status in ((True, "timeout"), (False, "error")):
            self.batches.clear()

            def broken(texts):
                if at_index:
                    self.batches.append(texts)
                    raise TimeoutError()
                if len(texts) == 1:
                    self.batches.append(texts)
                    raise ValueError()
                return self.embed(texts)

            result = worker.measure(pair(), "SD", broken)
            self.assertEqual(len(self.batches), 1 if at_index else 3)
            for row in result["rankings"]:
                self.assertEqual(row["S"]["status"], "ok")
                self.assertEqual(row["D"], {"status": status, "candidates": [], "digest": base.digest([])})
            result = worker.measure(pair(), worker.ALL, broken)
            for row in result["slots"]:
                self.assertTrue(all(row[m]["status"] == status for m in "DHPE"))
                self.assertTrue(all(row[m]["status"] == "ok" for m in "SLF"))
