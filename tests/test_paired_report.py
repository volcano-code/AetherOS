"""Public fixture encodings are synthetic. No subprocess, credentials or private examples."""

from copy import deepcopy
from hashlib import sha256
import json
import unittest
from unittest.mock import patch

from scripts.ci import paired_bge as bge, paired_worker as worker, paired_report as reports


def fake(texts):
    return [[float(i == sha256(t.encode()).digest()[0]) for i in range(1024)] for t in texts]


def trial(dense=True):
    families = reports.development()
    payload = reports.payload(families)
    encoder = bge.Encoder() if dense else None

    def stub(path, request):
        return {"model": bge.MODEL, "embeddings": fake(request["input"])}

    with patch.object(bge, "rpc", side_effect=stub):
        if dense:
            encoder(bge.PROBE)
        raw = worker.measure(json.loads(payload), encoder)
    raw.update(peak_bytes=42, python="3.12.16", machine="x86_64",
               model=None if not dense else {"version": "0.13.4", "startup_ns": 100,
                                            "probe_ns": 200, "calls": encoder.calls,
                                            "texts": encoder.texts},
               vectors=encoder.snapshot if dense else {})
    return raw


class PairedReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dense = trial()

    def test_only_projected_fields_are_sent_and_no_score_feedback(self):
        families = reports.development()
        data = json.loads(reports.payload(families))
        self.assertEqual(len(data), 24)
        for row in data:
            self.assertEqual(set(row), {"query", "files", "target"})
        self.assertNotIn(families[0]["gold"][0]["why"], str(data))

    def test_real_shape_has_all_pairs_and_identical_model_free_replay(self):
        result = reports.evaluate(self.dense, dense=True)
        self.assertEqual(len(result["rows"]), 120)
        self.assertEqual(set(result["summary"]), set("SLFDH"))
        self.assertEqual(result["summary"]["D"]["candidate_hits"], 30)
        for strategy in "SLFDH":
            self.assertLessEqual(result["summary"][strategy]["full_families"], 12)
            self.assertEqual(result["timing"][strategy]["warm_us"]["count"], 120)
            self.assertEqual(result["timing"][strategy]["first_us"]["count"], 24)
        self.assertEqual(reports.evaluate(self.dense, dense=True, scoring_ns=result["scoring_ns"]),
                         result)

    def test_wrong_vector_digest_missing_slot_invalid_timing_or_probe_blocked(self):
        for issue in ("missing", "digest", "extra", "dimension", "timing", "probe", "count"):
            raw = deepcopy(self.dense)
            if issue == "missing":
                raw["slots"][0].pop("H")
            elif issue == "digest":
                raw["slots"][1]["D"]["digest"] = "f" * 64
            elif issue == "extra":
                raw["vectors"]["unknown"] = "leaked"
            elif issue == "dimension":
                raw["vectors"][next(iter(raw["vectors"]))] = "AAAA"
            elif issue == "timing":
                raw["slots"][0]["S"]["ns"][1] = True
            elif issue == "probe":
                raw["vectors"][bge.key(bge.PROBE[1])] = raw["vectors"][bge.key(bge.PROBE[0])]
            else:
                raw["model"]["calls"] -= 1
            with self.subTest(issue=issue), self.assertRaises(ValueError):
                reports.evaluate(raw, dense=True)

    def test_lexical_has_no_dependency_on_vectors_and_keeps_failed_slots(self):
        raw = trial(False)
        slot = raw["slots"][0]["F"]
        slot.update(status="timeout", digest=None, ns=[80])
        result = reports.evaluate(raw, dense=False)
        self.assertEqual(len(result["rows"]), 72)
        self.assertEqual(result["summary"]["F"]["timeout"], 1)
        self.assertEqual(result["summary"]["F"]["queries"], 24)
        self.assertEqual(result["timing"]["F"]["warm_us"]["count"], 115)
        self.assertEqual(result["status"], "failed")
        with self.assertRaises(ValueError):
            reports.evaluate(raw, dense=True)

    def test_percentiles_by_nearest_rank(self):
        self.assertEqual(reports.percentiles([5000, 9000, 1000, 4000]),
                         {"p50": 4., "p95": 9., "count": 4})
