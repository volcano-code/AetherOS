"""Exercise the seal with throwaway data only. CI has no access to the private split."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from aetheros.evaluation import TASKS, grade
from aetheros.evaluation.split import (
    check_pair, decode_task, private_bytes, commitment, verify_commitment, screen,
)
from scripts.aetheros_eval_split import check_public, development_manifest


def example():
    return {
        "slug": "unused", "source": "separate/demo", "category": "transform", "family": "identity",
        "license": "MIT", "issue": "PRIVATE_ISSUE Return the input value unchanged.",
        "function": "echo", "before": "def echo(n):\n    return 0\n",
        "first": "def echo(n):\n    return 1\n", "reference": "def echo(n):\n    return n\n",
        "equivalent": "def echo(n):\n    answer = n\n    return answer\n",
        "development": [[[8], 8], [[9], 9]], "development_codes": ["eight", "nine"],
        "independent": [[[x], x] for x in range(4)],
    }


class SplitTests(unittest.TestCase):
    def test_public_data_is_locked_and_only_development_is_loadable(self):
        catalog = development_manifest()
        self.assertEqual(len(catalog["tasks"]), 10)
        self.assertEqual(catalog["protocol"]["route"], "offline-fixture-v1")
        self.assertEqual(len({t["family"] for t in catalog["tasks"]}), 10)
        self.assertGreaterEqual(len({t["category"] for t in catalog["tasks"]}), 5)
        lock = check_public()
        self.assertEqual(lock["count"], 10)
        self.assertEqual(lock["split"], "holdout")
        self.assertNotIn("tasks", lock)
        self.assertNotIn("reference", json.dumps(lock))
        task = decode_task(example())
        with self.assertRaises(ValueError):
            grade(task, task.before, None)

    def test_rejects_overlapping_examples_empty_suites_bad_keys_and_injected_identifiers(self):
        good = example()
        self.assertEqual(decode_task(good).function, "echo")
        for change in [
            {"slug": "a'\nINJECTED"}, {"function": "f(x)"}, {"extra": 1}, {"license": "?"},
            {"development": []}, {"independent": [[[1], 1]] * 4},
            {"development": [good["independent"][1], good["development"][1]]},
            {"before": "def echo(n):\n    return (\n"}, {"first": good["before"]},
            {"development_codes": ["bad", "bad"]}, {"source": "../private"},
        ]:
            with self.subTest(change=tuple(change)), self.assertRaises(ValueError):
                decode_task({**good, **change})

    def test_near_duplicates_cannot_cross_splits_by_renaming(self):
        task = decode_task(example())
        other = TASKS["pagination"]
        check_pair(task, other)
        renamed = other.before.replace("items", "data").replace("offset", "cursor")
        with self.assertRaises(ValueError):
            check_pair(replace(task, before=renamed), other)
        with self.assertRaises(ValueError):
            check_pair(replace(task, issue=other.issue.upper()), other)
        with self.assertRaises(ValueError):
            check_pair(replace(task, before=other.reference), other)

    def test_split_requires_exact_count_and_disallows_shared_provenance(self):
        item = example()
        for change in ({}, {"source": "issue-export/other"}, {"family": "cursor_progression"}):
            with self.subTest(change=tuple(change)), self.assertRaises(ValueError):
                screen({"version": 1, "split": "holdout", "tasks": [{**item, **change}] * 10})
        with self.assertRaises(ValueError):
            screen({"version": 1, "split": "holdout", "tasks": [item]})

    def test_public_commitment_binds_exact_bytes_and_protocol_without_private_content(self):
        raw = json.dumps({"PRIVATE_ISSUE": "secret"}).encode()
        with patch("aetheros.evaluation.split.screen", return_value=[None] * 10):
            public = commitment(raw, "a" * 64)
            self.assertNotIn("PRIVATE", json.dumps(public))
            for data, profile in [(raw + b" ", "a" * 64), (raw, "b" * 64)]:
                with self.assertRaises(ValueError):
                    verify_commitment(data, profile, public)
            with self.assertRaises(ValueError):
                verify_commitment(raw, "a" * 64, {**public, "count": 9})

    def test_private_file_requires_exclusive_owner_and_real_path(self):
        with tempfile.TemporaryDirectory() as root:
            file = Path(root) / "fixture"
            file.write_bytes(b"private")
            file.chmod(0o600)
            self.assertEqual(private_bytes(file), b"private")
            link = file.with_name("other")
            link.symlink_to(file)
            with self.assertRaises((ValueError, OSError)):
                private_bytes(link)
            file.chmod(0o644)
            with self.assertRaises(ValueError):
                private_bytes(file)

    def test_shared_oracle_inputs_and_renamed_answers_cannot_bypass_screening(self):
        a = TASKS["config"]
        b = decode_task(example())
        for replica in (replace(b, independent=a.independent),
                        replace(b, reference=a.reference.replace("resolve", "another"))):
            with self.assertRaises(ValueError):
                check_pair(a, replica)
