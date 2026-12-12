"""Validate the public retrieval fixtures without importing or executing their sources."""

import ast
from collections import defaultdict
import json
from pathlib import Path
import unittest


CORPUS = Path(__file__).resolve().parents[1] / "evals" / "retrieval" / "v1.json"


def unique_object(items):
    value = dict(items)
    if len(value) != len(items):
        raise ValueError("duplicate retrieval fixture field")
    return value


def read_cases():
    return json.loads(CORPUS.read_bytes(), object_pairs_hook=unique_object)


class RetrievalCorpusTests(unittest.TestCase):
    def test_public_schema_and_snapshots_are_distinct(self):
        self.assertTrue(CORPUS.is_file(), "public retrieval fixtures must ship with the benchmark")
        data = read_cases()
        self.assertEqual(set(data), {"version", "cases"})
        self.assertIs(type(data["version"]), int)
        self.assertEqual(data["version"], 1)
        cases = data["cases"]
        self.assertEqual(len(cases), 10)
        self.assertEqual(len({c["id"] for c in cases}), len(cases))
        self.assertEqual(len({json.dumps(c["files"], sort_keys=True) for c in cases}), len(cases))
        for case in cases:
            with self.subTest(case=case["id"]):
                self.assertEqual(set(case), {"id", "issue", "target", "files", "gold", "explanation"})
                self.assertRegex(case["id"], r"^[a-z][a-z_]+$")
                self.assertEqual(case["target"], "src/solution.py")
                self.assertIn(case["target"], case["files"])
                self.assertTrue(5 <= len(case["files"]) <= 7)
                self.assertTrue(case["issue"].strip() and case["explanation"].strip())
                self.assertNotIn(case["explanation"], case["issue"])
                for path, source in case["files"].items():
                    self.assertRegex(path, r"\Asrc/[a-z][a-z_]*\.py\Z")
                    self.assertNotRegex(path, r"test|oracle|holdout|private|secret|credential")
                    self.assertNotIn(case["explanation"], source)
                    self.assertTrue(0 < len(source.encode("utf-8")) <= 3072)
                    self.assertTrue(source.endswith("\n"))
                    self.assertTrue(ast.parse(source).body)

    def test_evidence_is_a_complete_statement_from_a_read_only_file(self):
        dual = 0
        for case in read_cases()["cases"]:
            with self.subTest(case=case["id"]):
                gold = case["gold"]
                self.assertIn(len(gold), (1, 2))
                self.assertEqual(len({ref["path"] for ref in gold}), len(gold))
                dual += len(gold) == 2
                for ref in gold:
                    self.assertEqual(set(ref), {"path", "start", "end"})
                    self.assertIs(type(ref["start"]), int)
                    self.assertIs(type(ref["end"]), int)
                    self.assertNotEqual(ref["path"], case["target"])
                    source = case["files"][ref["path"]]
                    spans = {(s.lineno, s.end_lineno) for s in ast.parse(source).body
                             if isinstance(s, (ast.Assign, ast.FunctionDef, ast.ClassDef))}
                    self.assertIn((ref["start"], ref["end"]), spans)
        self.assertEqual(dual, 2)

    def test_same_issue_and_target_have_different_correct_results_in_two_pairs(self):
        groups = defaultdict(list)
        for case in read_cases()["cases"]:
            groups[case["issue"], case["files"][case["target"]]].append(case)
        self.assertEqual(sorted(map(len, groups.values())), [1] * 6 + [2, 2])
        # These are hand-worked probes of the policies, independent of any ranker.
        # Parse literal constants only, never import a file from the fixture.
        probes = {
            "packing": (lambda units: (25 + units - 1) // units, {3, 4}),
            "renewal": (lambda hours: 48 <= hours, {True, False}),
        }
        for group in groups.values():
            if len(group) == 1:
                continue
            left, right = group
            self.assertEqual(left["gold"], right["gold"])
            ref, = left["gold"]
            files = left["files"]
            other = right["files"]
            self.assertEqual(files.keys(), other.keys())
            self.assertEqual([p for p in files if files[p] != other[p]], [ref["path"]])
            family = left["id"].split("_")[0]
            probe, outcomes = probes.pop(family)
            values = set()
            for snapshot in (files, other):
                source = snapshot[ref["path"]]
                stmt, = [s for s in ast.parse(source).body if s.lineno == ref["start"]]
                self.assertIsInstance(stmt, ast.Assign)
                values.add(probe(ast.literal_eval(stmt.value)))
            self.assertEqual(values, outcomes)
        self.assertFalse(probes)
