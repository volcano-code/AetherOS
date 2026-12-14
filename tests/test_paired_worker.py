"""Exercise the worker over fabricated inputs without Docker, Ollama or any labels."""

import unittest

from scripts.ci import paired_worker as worker


def pair():
    return [dict(query=q, target="src/solution.py", files={
        "src/solution.py": "pass\n", "src/mode.py": "MODE = 1\nFLAG = 4\n",
    }) for q in ("which mode", "how to pick a mode")]


class WorkerTests(unittest.TestCase):
    def test_only_projected_inputs_and_two_phrasings_per_snapshot(self):
        for field in ("gold", "id", "category", "answer", "why"):
            data = pair()
            data[1][field] = "unwanted"
            with self.assertRaises(ValueError):
                worker.measure(data, None)
        for data in ([], pair()[:1], [pair()[0]] * 2):
            with self.assertRaises(ValueError):
                worker.measure(data, None)
        data = pair()
        data[-1]["files"]["src/mode.py"] = "MODE = 2"
        with self.assertRaises(ValueError):
            worker.measure(data, None)

    def test_lexical_comparison_and_nearest_rank_digest(self):
        result = worker.measure(pair(), None)
        self.assertEqual(len(result["indices"]), 1)
        self.assertEqual(len(result["slots"]), 2)
        for row in result["slots"]:
            self.assertEqual(set(row), {"S", "L", "F"})
            for slot in row.values():
                self.assertEqual(slot["status"], "ok")
                self.assertEqual(len(slot["ns"]), 6)
                self.assertEqual(len(slot["digest"]), 64)

    def test_two_queries_share_only_the_document_embeddings(self):
        batches = []

        def encode(texts):
            batches.append(texts)
            return [[1., -1.] for _ in texts]

        result = worker.measure(pair(), encode)
        self.assertEqual(batches[0], ["MODE = 1", "FLAG = 4"])
        self.assertEqual(len(batches), 1 + 2 * 2 * 6)
        self.assertTrue(all(len(batch) == 1 for batch in batches[1:]))
        for row in result["slots"]:
            self.assertEqual(set(row), set("SLFDH"))
            self.assertTrue(all(s["status"] == "ok" for s in row.values()))

    def test_timeout_is_one_failed_slot_no_retry_or_replacement(self):
        def encode(texts):
            if len(texts) == 1:
                raise TimeoutError
            return [[1.] for _ in texts]

        result = worker.measure(pair(), encode)
        for row in result["slots"]:
            self.assertEqual(row["D"]["status"], "timeout")
            self.assertEqual(row["H"]["status"], "timeout")
            self.assertEqual(len(row["D"]["ns"]), 1)
            self.assertIsNone(row["D"]["digest"])
            self.assertEqual(row["F"]["status"], "ok")
