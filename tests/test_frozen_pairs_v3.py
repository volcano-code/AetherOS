"""Recompute the published six positions without inference or an upstream checkout."""

from copy import deepcopy
import json
import runpy
import unittest

from aetheros.history import study_v3 as s
from aetheros.history.pair_protocol import load_checked
from aetheros.history.snapshot import digest

ROOT = s.PUBLIC
INDEX = "06641e44e8152049e43bcf4bbae1db519b28ad2f5b0ebbe58a090246307bc0a3"


class PublishedPairs(unittest.TestCase):
    def setUp(self):
        self.audit = runpy.run_path(str(ROOT / "recount.py"))
        self.plan, self.frozen, self.report, self.batch = self.audit["load"](ROOT, INDEX)

    def test_approved_code_and_distinct_samples(self):
        sources = self.plan["protocol"]["source_sha256"]
        self.assertEqual(set(sources), set(s.SOURCES))
        for name, checksum in sources.items():
            self.assertEqual(digest((s.ROOT / name).read_bytes()), checksum, name)
        cases = self.plan["protocol"]["cases"]
        self.assertEqual({c["pr"] for c in cases}, {12882, 7085, 12719})
        self.assertTrue(all(len(c["readable"]) == 5 for c in cases))
        self.assertEqual(self.plan["protocol"]["encoder"], s.agent.search_v3.profile())
        self.assertEqual(self.plan["protocol"]["schedule"], s.SCHEDULE)

    def test_two_scorers_agree_and_reject_incomplete_results(self):
        actual = s.score(self.plan, self.frozen, self.batch, self.report["grades"])
        self.assertEqual(actual, self.report)
        self.assertEqual(self.audit["check"](ROOT, INDEX), actual["summary"])
        self.assertEqual(len(actual["rows"]), 6)
        self.assertEqual(actual["summary"]["paid_calls"], 0)
        for row in actual["rows"]:
            self.assertEqual(row["encoding_ms"] > 0, row["arm"] == "B")
            self.assertLessEqual(row["attempts"], 5)
        with self.assertRaises(ValueError):
            s.score(self.plan, self.frozen, self.batch, self.report["grades"][:-1])
        altered = deepcopy(self.report["grades"])
        next(g for g in altered if g)["grant"]["action_sha256"] = "0"*64
        with self.assertRaises(ValueError):
            s.score(self.plan, self.frozen, self.batch, altered)

    def test_presentation_keeps_review_separate(self):
        render = runpy.run_path(str(ROOT / "render.py"))
        data = render["load"]()
        self.assertEqual(data["summary"], self.report["summary"])
        self.assertEqual(data["index"], INDEX)
        self.assertEqual(len(data["cases"]), 3)
        table = list(render["rows"](data))
        self.assertEqual(len(table), 7)
        self.assertTrue(all(len(row) == len(table[0]) for row in table))
        self.assertEqual(set(r[0] for r in table[1:]), set(r["id"] for r in s.SCHEDULE))
        html = render["page"](data)
        self.assertNotIn("__DATA__", html)
        payload = html.split('id="data">', 1)[1].split("</script>", 1)[0]
        self.assertEqual(json.loads(payload), data)
        manifest = load_checked(ROOT / "review/candidates.json", "92204659e80de3eba6a8cb57e2eb1d1edb58e4bb53c1e55022ad5c31be6ab97e")
        self.assertFalse(manifest["affects_score"])
        self.assertEqual(manifest["new_model_calls"], 0)
        self.assertEqual(manifest["index_sha256"], INDEX)
        for record, row in zip(manifest["entries"], self.frozen["rows"], strict=True):
            if record["status"] == "proposed":
                self.assertIsNone(row["proposal"]["candidate_sha256"])
                edit, = [e for e in row["events"] if e["stage"] == "edit"]
                self.assertEqual(record["first_edit_sha256"], s.fingerprint(edit))
