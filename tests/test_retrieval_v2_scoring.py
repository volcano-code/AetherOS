"""Exercise scoring with in-memory source statements and fixed rankings only."""

from hashlib import sha256
import json
import unittest
from unittest.mock import patch

from aetheros.retrieval.index import Index
from aetheros.retrieval.v2.corpus import profile
from aetheros.retrieval.v2.scoring import score, summarize


def fixture(dual=False, padding="字" * 300):
    path = "src/others.py"
    files = {
        "src/solution.py": "def total(n):\n    return n\n",
        "src/rule.py": "@register\ndef count(n):\n    return n * 3\n",
        "src/fee.py": "FEE = 4\n" if dual else "FEE = 2\n",
        path: f'LABEL = "{padding}"\n' + "".join(f"N{i} = {i}\n" for i in range(14)),
    }
    spans = [("src/rule.py", 1, 3), ("src/fee.py", 1, 1)]
    spans.extend((path, n, n) for n in range(1, 16))
    labels = [{"path": p, "start": a, "end": b, "why": "Sample statement for scoring."}
              for p, a, b in spans]
    count = 2 if dual else 1
    family = {
        "id": "pair" if dual else "single", "category": "dual" if dual else "terminology",
        "rule": "charges_with_fee" if dual else "charges", "target": "src/solution.py",
        "files": files,
        "queries": {"original": "How many units should we charge for this order?",
                    "paraphrase": "Compute the total for the order in 元 using the rules."},
        "gold": labels[:count], "excluded": labels[count:],
    }
    profile(family)
    index = Index(files, family["target"])
    return family, [index.read(*span) for span in spans]


def size(family, variant, refs):
    target = family["target"]
    payload = {"issue": family["queries"][variant], "target": target,
               "source": family["files"][target], "citations": refs}
    return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode())


class ScoringTests(unittest.TestCase):
    def test_rank_loss_and_candidate_loss_are_distinct(self):
        family, (a, b, _, x, y, z, *_) = fixture(dual=True)
        ranked = [x, y, z, b]
        row = score(family, "original", "S", ranked)
        self.assertEqual(row["candidates"],
                         [{k: v for k, v in r.items() if k != "text"} for r in ranked])
        self.assertEqual(row["missed"], [
            {"path": a["path"], "start": 1, "end": 3, "rank": None, "reason": "candidate"},
            {"path": b["path"], "start": 1, "end": 1, "rank": 4, "reason": "rank"},
        ])
        self.assertEqual((row["candidate_hits"], row["top3_hits"], row["hits"]), (1, 0, 0))
        self.assertEqual((row["candidate_recall"], row["candidate_precision"]), (0.5, 0.25))
        self.assertEqual((row["kept"], row["truncated"]), (3, 0))
        self.assertNotIn("why", json.dumps(row))
        self.assertEqual(json.loads(json.dumps(row, allow_nan=False)), row)

    def test_overflow_discards_the_rest_even_if_later_evidence_would_fit(self):
        family, (a, b, huge, *_) = fixture(dual=True)
        for ranked, kept in (([huge, a, b], 0), ([a, huge, b], 1)):
            row = score(family, "paraphrase", "F", ranked)
            self.assertTrue(row["candidate_full_coverage"])
            self.assertTrue(row["top3_full_coverage"])
            self.assertFalse(row["full_coverage"])
            self.assertEqual((row["top3_hits"], row["top3_precision"]), (2, 2 / 3))
            self.assertEqual((row["hits"], row["kept"], row["truncated"]), (kept, kept, 3 - kept))
            self.assertEqual(row["precision"], 1 if kept else None)
            self.assertEqual([(m["reason"], m["rank"]) for m in row["missed"]],
                             [("budget", n) for n in range(2 + kept, 4)])
            self.assertEqual(row["context_bytes"], size(family, "paraphrase", ranked[:kept]))

    def test_exact_compact_json_utf8_boundary(self):
        family, refs = fixture(padding="")
        room = 1200 - size(family, "paraphrase", [refs[2]])
        for extra in (0, 1):
            family, refs = fixture(padding="元" + "x" * (room - 3 + extra))
            row = score(family, "paraphrase", "D", [refs[2]])
            self.assertEqual(row["kept"], 1 - extra)
            expected = size(family, "paraphrase", []) if extra else 1200
            self.assertEqual(row["context_bytes"], expected)

    def test_rank_limits_apply_before_slicing_or_deduplication(self):
        family, refs = fixture()
        for strategy, limit in (("S", 5), ("L", 5), ("D", 5), ("F", 10), ("H", 15)):
            with self.subTest(strategy=strategy):
                row = score(family, "original", strategy, refs[:limit])
                self.assertEqual(len(row["candidates"]), limit)
                with self.assertRaises(ValueError):
                    score(family, "original", strategy, refs[:limit + 1])
        for invalid in (None, {}, tuple(refs[:2]), [None], [refs[0], refs[0]]):
            with self.assertRaises(ValueError):
                score(family, "original", "S", invalid)

    def test_every_candidate_must_be_a_complete_independently_verified_statement(self):
        family, (a, b, huge, x, *_) = fixture()
        index = Index(family["files"], family["target"])
        wrong = dict(a, text="pass", sha256=sha256(b"pass").hexdigest())
        for invalid in (huge, wrong, index.read(a["path"], 2, 3), dict(a, extra=1),
                        dict(a, path=family["target"]), dict(a, path="src/unknown.py"),
                        dict(a, start=True), dict(a, end=3.0), dict(a, start=0),
                        dict(a, end=4), dict(a, revision="0" * 64), dict(a, text="bogus"),
                        dict(a, sha256="0" * 64), {k: v for k, v in a.items() if k != "text"}):
            with patch.object(Index, "read", return_value=invalid), self.assertRaises(ValueError):
                score(family, "original", "L", [huge, b, x, invalid])

    def test_last_fused_rank_is_bound_even_to_changes_in_target_source(self):
        family, refs = fixture()
        files = dict(family["files"])
        files[family["target"]] += "# new snapshot\n"
        stale = Index(files, family["target"]).read("src/rule.py", 1, 3)
        with self.assertRaises(ValueError):
            score(family, "paraphrase", "H", refs[1:15] + [stale])

    def test_macro_recall_and_micro_precision_at_each_stage(self):
        one, (a, b, _, x, y, *_) = fixture()
        two, (c, d, huge, *_) = fixture(dual=True)
        rows = [score(one, "original", "H", [x, a]),
                score(two, "original", "H", [c, huge, d]),
                score(two, "paraphrase", "H", [c, d]),
                score(one, "paraphrase", "H", [b, x, y, a])]
        report = summarize(rows)
        self.assertEqual((report["families"], report["queries"], report["gold_count"]), (2, 4, 6))
        self.assertEqual((report["candidate_count"], report["top3_count"], report["kept"]),
                         (11, 10, 8))
        self.assertEqual(report["context_bytes"], sum(r["context_bytes"] for r in rows))
        self.assertEqual(report["mean_bytes"], report["context_bytes"] / 4)
        self.assertEqual(report["truncated"], 2)
        for prefix, expected in (("candidate_", (6, 1, 4, 2, 6 / 11)),
                                 ("top3_", (5, 0.75, 3, 1, 5 / 10)),
                                 ("", (4, 0.625, 2, 0, 4 / 8))):
            keys = ("hits", "macro_recall", "full_queries", "full_families", "precision")
            self.assertEqual(tuple(report[prefix + k] for k in keys), expected)

    def test_failures_and_empty_results_keep_their_slots(self):
        one, refs = fixture()
        two, other = fixture(dual=True)
        rows = [score(one, "original", "S", [], status="error"),
                score(one, "paraphrase", "S", [], status="timeout"),
                score(two, "original", "S", []),
                score(two, "paraphrase", "S", [other[2]])]
        report = summarize(rows)
        self.assertEqual((report["error"], report["timeout"], report["empty"],
                          report["empty_candidates"]), (1, 1, 2, 1))
        self.assertEqual(report["macro_recall"], 0)
        self.assertIsNone(report["precision"])
        self.assertEqual(report["candidate_precision"], 0)
        for prefix in ("candidate_", "top3_", ""):
            self.assertIsNone(summarize(rows[:2])[prefix + "precision"])
            pair = [rows[0], score(one, "paraphrase", "S", refs[:1])]
            self.assertEqual(summarize(pair)[prefix + "macro_recall"], 0.5)
        for status in ("timeout", "error", "unknown"):
            with self.assertRaises(ValueError):
                score(one, "original", "S", refs[:1], status=status)
        with self.assertRaises(ValueError):
            score(one, "original", "S", [], status="unknown")

    def test_reject_invalid_slots_and_incomplete_or_mixed_pairs(self):
        family, _ = fixture()
        with self.assertRaises(ValueError):
            score(family, "other", "S", [])
        with self.assertRaises(ValueError):
            score(family, "original", "other", [])
        first = score(family, "original", "S", [])
        second = score(family, "paraphrase", "S", [])
        for invalid in ([], [first], [first, first], [first, second, second],
                        [first, dict(second, strategy="D")], [first, dict(second, revision="0")],
                        [first, dict(second, variant="other")], [first, dict(second, gold_count=2)],
                        [first, dict(second, category="budget")]):
            with self.assertRaises(ValueError):
                summarize(invalid)
