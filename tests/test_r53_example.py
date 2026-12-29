"""A reviewed preview must not silently borrow the historical successful run."""

from copy import deepcopy
from unittest import TestCase

from scripts import aetheros_causal_example as example


class Example(TestCase):
    @classmethod
    def setUpClass(cls):
        _, cls.contract, cls.data = example.inputs("rules")
        cls.runs = example.load(example.EV / "rules/native.json")

    def test_same_original_and_expected_collection_when_checked_on_the_preview(self):
        record = example.replay("rules", None)
        results = record["results"]
        self.assertEqual(results["parent"]["failures"], [16])
        self.assertEqual(results["reference"], results["candidate"])
        self.assertEqual(results["candidate"]["passed"], 17)
        self.assertEqual(record["status"], "review")
        self.assertIsNone(self.data["session"])
        self.assertEqual(self.data["attempts"][0]["origin"], "rule")

    def test_no_reusing_a_reference_receipt_or_switching_the_suite(self):
        checks = deepcopy(self.runs)
        checks["runs"]["candidate"] = checks["runs"]["reference"]
        with self.assertRaises(ValueError):
            example.validate(self.data, self.contract, checks)
        for field in ("collection", "environment"):
            checks = deepcopy(self.runs)
            checks["runs"]["candidate"][field] = "0" * 64
            with self.assertRaises(ValueError):
                example.validate(self.data, self.contract, checks)
        checks = deepcopy(self.runs)
        checks["runs"]["candidate"]["nodes"].pop()
        with self.assertRaises(ValueError):
            example.validate(self.data, self.contract, checks)

    def test_patch_must_be_bound_to_this_proposal(self):
        for field in ("preview", "patch"):
            checks = dict(self.runs, **{field: "0" * 64})
            with self.assertRaises(ValueError):
                example.validate(self.data, self.contract, checks)
