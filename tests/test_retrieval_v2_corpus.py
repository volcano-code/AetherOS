"""Check the annotation contract without a search, a model or private data."""

from copy import deepcopy
import json
from unittest.mock import patch
import unittest

from aetheros.retrieval.v2.corpus import decode, profile, requests


def example():
    return {
        "id": "studio", "rule": "studio_pause", "category": "terminology",
        "queries": {
            "original": "How long is the required pause between studio recording sessions?",
            "paraphrase": "Use the configured downtime before the next take in the sound booth.",
        },
        "target": "src/solution.py",
        "files": {
            "src/solution.py": "def delay(end):\n    return end + 1\n",
            "src/rooms.py": "REST = (\n    17\n)\nDAY = 180\n",
            "src/staff.py": "BREAKS = 30\n", "src/rates.py": "RATE = 200\n",
        },
        "gold": [{"path": "src/rooms.py", "start": 1, "end": 3,
                  "why": "The interval applies to the entire room."}],
        "excluded": [
            {"path": "src/rooms.py", "start": 4, "end": 4,
             "why": "Day length sets the booking horizon."},
            {"path": "src/staff.py", "start": 1, "end": 1,
             "why": "This interval governs employees only."},
            {"path": "src/rates.py", "start": 1, "end": 1,
             "why": "The hourly charge is unrelated to gaps."},
        ],
    }


class FamilyTests(unittest.TestCase):
    def test_queries_share_a_snapshot_and_only_search_fields_leave_the_host(self):
        family = example()
        meta = profile(family)
        self.assertEqual((meta["gold_count"], meta["statements"]), (1, 4))
        self.assertEqual(len(meta["revision"]), 64)
        self.assertEqual(set(meta["contexts"]), {"original", "paraphrase"})
        first, second = requests(family)
        self.assertEqual(first, {"query": family["queries"]["original"],
                                 "target": family["target"], "files": family["files"]})
        self.assertEqual(second, dict(first, query=family["queries"]["paraphrase"]))
        first["files"].clear()
        self.assertEqual(len(second["files"]), 4)
        self.assertEqual(len(family["files"]), 4)

    def test_whole_statement_and_closed_rationales(self):
        for update in ({"start": True}, {"end": 2}, {"path": "src/solution.py"},
                       {"end": 3.0}, {"why": "  "}, {"answer": "no"}, {"start": 0}):
            family = example()
            family["gold"][0].update(update)
            with self.subTest(keys=list(update)), self.assertRaises(ValueError):
                profile(family)
        for mutation in ("gap", "duplicate", "conflict", "mismatch"):
            family = example()
            if mutation == "gap":
                family["excluded"].pop()
            elif mutation == "duplicate":
                family["excluded"].append(family["excluded"][0])
            elif mutation == "conflict":
                family["excluded"].extend(family["gold"])
            else:
                family["category"] = "dual"
                family["gold"].append(family["excluded"].pop(0))
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                profile(family)

    def test_reconstruction_compares_source_with_index(self):
        with patch("aetheros.retrieval.index.Index.read", return_value={"text": "wrong"}):
            with self.assertRaises(ValueError):
                profile(example())

    def test_both_queries_must_fit_all_required_evidence(self):
        family = example()
        family["category"] = "dual"
        family["gold"].append(family["excluded"].pop())
        self.assertEqual(profile(family)["gold_count"], 2)
        family["files"]["src/rates.py"] = "RATE = '" + "元" * 112 + "'\n"
        family["queries"]["paraphrase"] = "Check the configured time for " + "声" * 147
        with self.assertRaises(ValueError):
            profile(family)

    def test_budget_category_has_a_witness_for_both_queries(self):
        family = example()
        family["category"] = "budget"
        with self.assertRaises(ValueError):
            profile(family)
        family["files"]["src/rooms.py"] = "REST = (\n '" + "a" * 640 + "'\n)\nDAY = 180\n"
        for context in profile(family)["contexts"].values():
            self.assertLessEqual(context["gold_bytes"], 1200)
            self.assertGreater(context["overflow_pairs"], 0)

    def test_duplicate_rewrites_unsafe_paths_and_empty_references_are_invalid(self):
        for mutation in ("same", "missing", "extra", "query", "path", "empty", "target", "meta"):
            family = example()
            q = family["queries"]
            if mutation == "same":
                q["paraphrase"] = q["original"].upper().replace(" ", "  ")
            elif mutation == "missing":
                del q["original"]
            elif mutation == "extra":
                q["gold"] = "a" * 60
            elif mutation == "query":
                q["original"] = "字" * 172
            elif mutation == "path":
                family["files"]["src/test_rule.py"] = "pass"
            elif mutation == "empty":
                family["files"]["src/blank.py"] = "# no statement\n"
            elif mutation == "target":
                family["files"]["src/solution.py"] = "def ("
            else:
                family["extra"] = True
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                profile(family)

    def test_decode_requires_two_queries_per_family_and_equal_strata(self):
        data = {"version": 2, "split": "development", "families": [example()] * 12}
        for change in ({}, {"families": []}, {"split": "holdout"}, {"version": 2.0},
                       {"families": [example()] * 11}, {"extra": True}):
            with self.subTest(change=tuple(change)), self.assertRaises(ValueError):
                decode(json.dumps({**data, **change}).encode(), "development")
        with self.assertRaises(ValueError):
            decode(b'{"version":1,"version":2}', "holdout")

    def test_source_is_data_only(self):
        family = deepcopy(example())
        family["files"]["src/rates.py"] = "raise RuntimeError('not executable')\n"
        self.assertEqual(profile(family)["statements"], 4)
