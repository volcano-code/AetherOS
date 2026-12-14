"""Consistency of the actual public trials. Only JSON, hashes and arithmetic."""

from copy import deepcopy
from hashlib import sha256
import unittest
from pathlib import Path
from unittest.mock import patch

from aetheros.effects.gateway import content_digest
from scripts import aetheros_real_score as score
from scripts.aetheros_real_view import render

ROOT = Path(__file__).resolve().parents[1] / "docs/evidence/r3-05"


class RealEvidence(unittest.TestCase):
    def setUp(self):
        self.report = score.read(ROOT / "report.json")
        self.sources = score.read(ROOT / "candidates.json")

    def test_real_receipts_replay_without_an_executor(self):
        self.assertEqual(sha256((ROOT / "report.json").read_bytes()).hexdigest(), "14139e07f248773c0e7c3651d6df742d58fb5624449e5e13709235b79f77f9d0")
        with patch.object(score, "grade", side_effect=AssertionError):
            summary = score.replay(self.report, self.sources)
            self.assertEqual(summary["planned"], 10)
            self.assertEqual(summary["first_passed"], 8)
            self.assertEqual(summary["final_passed"], 8)
            self.assertEqual(summary["valid_pairs"] + summary["unpaired"], 10)
            self.assertIsNone(summary["usage"])
            self.assertIsNone(summary["tokens_per_success"])
            self.assertIsNone(summary["billed_cost"])
        interrupted = self.report["trials"][5]["trace"]
        self.assertIsNone(interrupted["totals"]["model_calls"])
        self.assertEqual(interrupted["rounds"][0]["proposal"]["status"], "unconfirmed")
        self.assertEqual(self.report["plan"]["rules"]["approval"], "automatic_fixture_per_action")
        self.assertEqual(self.report["plan"]["inference"]["network"], "none")
        self.assertEqual(self.report["plan"]["rules"]["denominator"], 10)

    def test_broken_freeze_and_recomputed_hash_do_not_admit_changed_results(self):
        for field in ("duplicate", "counter", "target", "summary", "source", "grade", "time"):
            report, sources = deepcopy(self.report), deepcopy(self.sources)
            row = report["trials"][0]["trace"]["rounds"][0]
            if field == "duplicate":
                report["trials"][1] = report["trials"][0]
            elif field == "counter":
                row["proposal"]["calls"][0]["usage"]["total_tokens"] += 1
            elif field == "target":
                report["plan"]["inference"]["network"] = "external"
            elif field == "summary":
                report["summary"]["final_passed"] += 1
            elif field == "source":
                sources["config"]["1"] += " "
                report["sources_sha256"] = content_digest(sources)
            elif field == "time":
                row["proposal"]["calls"][0]["provider_ms"] = -1
            else:
                row["independent"]["matched"] = 0
            report.pop("results_sha256")
            report["results_sha256"] = content_digest(report)
            with self.assertRaises(ValueError):
                score.replay(report, sources)

    def test_public_dashboard_embeds_no_candidate_or_outbound_resources(self):
        page = render(self.report, self.sources)
        self.assertNotIn("/*VERIFIED_REPORT*/", page)
        self.assertNotIn("def resolve(", page)
        self.assertNotIn("https://", page)
        self.assertIn("default-src 'none'", page)

    def test_full_repeat_is_distinct_with_same_policy(self):
        repeat = ROOT / "repeat"
        report = score.read(repeat / "report.json")
        sources = score.read(repeat / "candidates.json")
        self.assertEqual(sha256((repeat / "report.json").read_bytes()).hexdigest(), "6e3974e6895dfaa289d5cd16c2b60d39b1e382efa8bc821b100f229fcdaaa3dd")
        summary = score.replay(report, sources)
        self.assertEqual(summary["first_passed"], 8)
        self.assertEqual(summary["final_passed"], 9)
        self.assertEqual(summary["planned"], 10)
        self.assertEqual(summary["valid_pairs"] + summary["unpaired"], 10)
        page = render(self.report, self.sources, comparison=(report, sources))
        self.assertIn(report["plan"]["commit"][:7], page)
        self.assertIn(self.report["plan"]["commit"][:7], page)
        with self.assertRaises(ValueError):
            render(self.report, self.sources, comparison=(self.report, self.sources))
        report["plan"]["budget"]["output_tokens"] += 1
        with self.assertRaises(ValueError):
            render(self.report, self.sources, comparison=(report, sources))
