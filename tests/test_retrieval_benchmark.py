"""Measure evidence only after validating and budgeting the retrieved source blocks."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from aetheros.retrieval.index import Index
from aetheros.retrieval import benchmark


TARGET = "src/solution.py"
RULE = "src/rule.py"


def ref(line):
    return {"path": RULE, "start": line, "end": line}


def case(name="alpha", *, source="A=1\nB=2\nC=3\n", gold=(1,)):
    return {
        "id": name, "target": TARGET, "files": {TARGET: "pass\n", RULE: source},
        "issue": "查询", "gold": [ref(line) for line in gold],
        "explanation": "not included in the search query",
    }


def read(row, *lines):
    index = Index(row["files"], TARGET)
    return [index.read(**ref(n)) for n in lines]


class RetrievalBenchmarkTests(unittest.TestCase):
    def test_load_rejects_modified_evidence_even_if_json_is_still_valid(self):
        self.assertEqual(len(benchmark.load_cases()), 10)
        with tempfile.TemporaryDirectory() as directory:
            edited = Path(directory) / "v1.json"
            edited.write_bytes(benchmark.CORPUS.read_bytes().replace(b"CARTON_UNITS = 8",
                                                                    b"CARTON_UNITS = 9"))
            with patch.object(benchmark, "CORPUS", edited), self.assertRaises(ValueError):
                benchmark.load_cases()

    def test_issue_only_and_no_calls_for_fixed_context(self):
        cases = benchmark.load_cases()
        indices = {c["id"]: Index(c["files"], c["target"]) for c in cases}
        requests = []

        def search(name, strategy, query, k):
            requests.append((name, strategy, query, k))
            return indices[name].search(query, strategy, k)

        report = benchmark.evaluate(cases, search)
        self.assertEqual(requests, [(c["id"], s, c["issue"], 3) for c in cases
                                    for s in ("path", "symbol", "lexical")])
        self.assertEqual(len(report["rows"]), 40)
        self.assertEqual(report["budget"], {"bytes": 1200, "k": 3})
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
        self.assertNotIn("def cartons_needed", json.dumps(report))
        self.assertTrue(all(0 < r["context_bytes"] <= 1200 for r in report["rows"]))
        baseline = report["summary"]["fixed"]
        self.assertEqual((baseline["cases"], baseline["returned"], baseline["hits"]), (10, 0, 0))
        self.assertIsNone(baseline["precision"])
        self.assertIsNone(baseline["source_validity"])
        self.assertEqual(report, benchmark.evaluate(cases, search))

    def test_macro_recall_and_micro_precision_use_surviving_citations_only(self):
        first, second = case(), case("beta", gold=(1, 2))
        rankings = {"alpha": read(first, 2, 1, 3), "beta": read(second, 1)}
        report = benchmark.evaluate([first, second], lambda name, *_: rankings[name])
        stats = report["summary"]["lexical"]
        self.assertEqual(stats["hits"], 2)
        self.assertEqual(stats["precision"], 2 / 4)
        self.assertEqual(stats["recall_at_1"], (0 + 1 / 2) / 2)
        self.assertEqual(stats["recall_at_3"], (1 + 1 / 2) / 2)
        self.assertEqual(stats["source_validity"], 1)
        self.assertEqual((stats["full_coverage"], stats["coverage_rate"]), (1, 0.5))
        row = report["rows"][-1]
        self.assertEqual(row["missed"], [ref(2)])
        self.assertFalse(row["full_coverage"])
        self.assertEqual(row["citations"][0]["sha256"], rankings["beta"][0]["sha256"])
        self.assertNotIn("text", row["citations"][0])

    def test_json_utf8_budget_includes_quotes_and_prevents_skipping_a_large_first_hit(self):
        # The escaped quotes, newline, two Chinese characters, target path, citation
        # metadata and envelope occupy 288 bytes. Each additional é costs two bytes.
        for length, accepted in ((456, 1), (457, 0)):
            row = case(source='A="' + "é" * length + '"\nB=0\nC=1\n')
            ranked = read(row, 1, 2, 3)
            report = benchmark.evaluate([row], lambda *_: ranked)
            result = report["rows"][-1]
            self.assertEqual((result["ranked"], result["returned"]), (3, accepted))
            self.assertEqual(result["recall_at_3"], accepted)
            self.assertEqual(report["summary"]["lexical"]["truncated"], 3 - accepted)
            if accepted:
                self.assertEqual(result["context_bytes"], 1200)
            else:
                self.assertEqual(result["context_bytes"], report["rows"][0]["context_bytes"])
                self.assertEqual(result["missed"], [ref(1)])
                self.assertIsNone(result["precision"])

    def test_every_result_is_rebound_to_a_complete_block_in_this_snapshot(self):
        row = case(source="A=1\ndef run():\n    return A\n")
        hit, = read(row, 1)
        index = Index(row["files"], TARGET)
        for bad in (None, hit, (hit,), [None], [hit, hit], [hit] * 4, [{}],
                    [dict(hit, extra="unexpected")], [dict(hit, text="FORGED")],
                    [dict(hit, sha256="a" * 64)], [dict(hit, revision="b" * 64)],
                    [dict(hit, start=True)], [dict(hit, end=1.0)], [dict(hit, path=TARGET)],
                    [index.read(RULE, 2, 2)], [index.read(RULE, 1, 3)]):
            with self.subTest(data=bad), self.assertRaises(ValueError):
                benchmark.evaluate([row], lambda *_: bad)

    def test_a_shared_excerpt_bug_cannot_certify_its_own_incorrect_text(self):
        row = case()
        # Simulate a renderer regression affecting both search and read. Even
        # a consistent digest cannot make the wrong excerpt true of line one.
        wrong, = read(row, 2)
        wrong.update(start=1, end=1)
        with patch.object(Index, "read", return_value=wrong), self.assertRaises(ValueError):
            benchmark.evaluate([row], lambda *_: [wrong])

    def test_a_forged_hit_beyond_the_cutoff_still_fails_verification(self):
        row = case(source='A="' + "é" * 457 + '"\nB=0\n')
        hits = read(row, 1, 2)
        hits[1]["text"] = "forged"
        with self.assertRaises(ValueError):
            benchmark.evaluate([row], lambda *_: hits)

    def test_bad_cases_do_not_generate_empty_or_misleading_scores(self):
        bad_base = case()
        bad_base["files"][TARGET] = "x" * 1200
        for cases in ([], [case(), case()], [bad_base], [case(gold=())], [case(gold=(1, 1))],
                      [case(gold=(4,))]):
            with self.subTest(count=len(cases)), self.assertRaises(ValueError):
                benchmark.evaluate(cases, lambda *_: [])
