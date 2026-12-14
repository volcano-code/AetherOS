"""Screen topic, code and query overlap without opening any private files."""

from copy import deepcopy
import json
import unittest

from aetheros.retrieval.benchmark import load_cases
from aetheros.retrieval.v2.split import screen
from test_retrieval_v2_corpus import example


def independent():
    row = example()
    row.update(id="station", rule="station_display")
    row["files"]["src/solution.py"] = (
        "def caption(name, line):\n    if not name:\n        return ''\n"
        "    return f'{name} {line}'\n")
    row["files"] = {
        row["target"]: row["files"][row["target"]],
        "src/signs.py": "DIVIDER = ' - '\nMAX_TITLE = 80\n",
        "src/clock.py": "DELAY = 12\n", "src/maps.py": "LINE_COLOUR = 'blue'\n",
    }
    row["gold"] = [{"path": "src/signs.py", "start": 1, "end": 1,
                    "why": "This is the separator on each platform sign."}]
    row["excluded"] = [
        {"path": "src/signs.py", "start": 2, "end": 2, "why": "Limit on the sign length only."},
        {"path": "src/clock.py", "start": 1, "end": 1, "why": "Clock update delay in seconds."},
        {"path": "src/maps.py", "start": 1, "end": 1, "why": "Line colour affects the map only."},
    ]
    row["queries"] = {
        "original": "Which characters separate the train line from the destination on signs?",
        "paraphrase": "Display the route and stop name using the signage team's standard divider.",
    }
    return row


class SplitTests(unittest.TestCase):
    def test_screen_compares_with_each_legacy_catalog_and_within_splits(self):
        a, b = example(), independent()
        screen([a], [b])
        for left, right in (([a, a], []), ([a], [b, b]), ([a], [a])):
            with self.assertRaises(ValueError):
                screen(left, right)
        for prior in (load_cases()[0]["issue"], load_cases()[-1]["issue"]):
            b["queries"]["paraphrase"] = prior
            with self.assertRaises(ValueError):
                screen([a, b])
        from aetheros.evaluation import TASKS
        b["queries"]["paraphrase"] = TASKS["pagination"].issue
        with self.assertRaises(ValueError):
            screen([a], [b])

    def test_shared_rule_or_reference_snapshot_cannot_hide_behind_new_ids(self):
        row = example()
        for key in ("id", "rule", "sources"):
            other = independent()
            if key == "sources":
                other["files"] = {other["target"]: other["files"][other["target"]]}
                for path, value in row["files"].items():
                    if path != row["target"]:
                        other["files"][path] = value
            else:
                other[key] = row[key]
            with self.subTest(key=key), self.assertRaises(ValueError):
                screen([row], [other])

    def test_reusing_most_of_the_reference_tree_with_one_replacement_is_blocked(self):
        row, other = example(), independent()
        other["files"]["src/clock.py"] = row["files"]["src/staff.py"]
        other["files"]["src/maps.py"] = row["files"]["src/rates.py"]
        with self.assertRaises(ValueError):
            screen([row], [other])

    def test_rewording_overlap_across_either_query_needs_a_new_family(self):
        row = example()
        variants = [
            row["queries"]["paraphrase"].upper().replace(" ", " -- "),
            row["queries"]["original"].replace("studio", "local studio"),
            " ".join(reversed(row["queries"]["original"].split())),
        ]
        for text in variants:
            other = independent()
            other["queries"]["original"] = text
            with self.subTest(query=text), self.assertRaises(ValueError):
                screen([row], [other])

    def test_code_skeleton_survives_renames_reformatting_and_literal_changes(self):
        row = example()
        other = independent()
        other["files"][other["target"]] = "def fresh(clock):\n  # revised\n  return clock + 7000\n"
        with self.assertRaises(ValueError):
            screen([row], [other])

    def test_public_data_has_no_answer_or_metadata_in_ranker_requests(self):
        from aetheros.retrieval.v2.corpus import requests
        row = independent()
        before = deepcopy(row)
        for fields in requests(row):
            self.assertEqual(set(fields), {"query", "files", "target"})
            self.assertNotIn(row["rule"], json.dumps(fields))
            self.assertNotIn(row["gold"][0]["why"], json.dumps(fields))
        self.assertEqual(row, before)
