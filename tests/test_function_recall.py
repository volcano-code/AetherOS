"""The development report scores exact function identity before model selection."""

import json
import unittest

from scripts import aetheros_function_recall as recall


class FunctionRecall(unittest.TestCase):
    def setUp(self):
        path = "src/example/sample.py"
        files = {path: b"def begin():\n    return 1\n\ndef finish():\n    return 0\n"}
        self.task = recall.pair_agent.View(files, "a" * 40, "begin", path)
        self.ends = recall.definitions(files)
        self.refs = recall.function_search.search(files, self.task.revision, "begin")
        self.first = (path, "begin", 1)
        self.last = (path, "finish", 4)

    def test_same_file_is_not_an_identical_function(self):
        missed = recall.measure(self.task, self.refs, self.ends, self.last)
        self.assertIsNone(missed["expected_rank_at_3"])
        hit = recall.measure(self.task, self.refs, self.ends, self.first)
        self.assertEqual(hit["expected_rank_at_3"], 1)

    def test_incorrect_or_duplicate_references_rejected(self):
        ref, = self.refs
        for changed in (dict(end=4), dict(start=True), dict(function_start=4), dict(symbol="other"),
                        dict(sha256="0" * 64), dict(revision="0" * 40), dict(rank=1)):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                recall.measure(self.task, [dict(ref, **changed)], self.ends, self.first)
        with self.assertRaises(ValueError):
            recall.measure(self.task, [ref, ref], self.ends, self.first)

    def test_recorded_result_summarizes_only_the_five_known_development_issues(self):
        data = json.loads((recall.ROOT / "docs/evidence/r4-07/development.json").read_bytes())
        self.assertTrue(data["used_for_tuning"])
        self.assertFalse(data["holdout"])
        self.assertEqual(data["summary"], recall.summarize(data["tasks"]))
        self.assertEqual([r["case"] for r in data["tasks"]], list(recall.EXPECTED))
        for row in data["tasks"]:
            for result in row["results"].values():
                self.assertEqual([r["rank"] for r in result["top3"]], [1, 2, 3])
                expected = row["expected"]
                rank = next((r["rank"] for r in result["top3"]
                             if all(r["citation"][k] == v for k, v in expected.items())), None)
                self.assertEqual(rank, result["expected_rank_at_3"])
