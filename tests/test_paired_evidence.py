"""Release regression for the published, public-only BGE run. No model inference."""

from hashlib import sha256
from pathlib import Path
import unittest

from scripts import aetheros_retrieval_v2 as cli


class EvidenceTests(unittest.TestCase):
    def test_frozen_public_inputs_reproduce_all_120_rankings(self):
        folder = Path(__file__).resolve().parents[1] / "docs/evidence/r2-03"
        raw = (folder / "comparison.json").read_bytes()
        self.assertEqual(sha256(raw).hexdigest(),
                         "c985e87042d99c532e65af24dc508534f0bde78a377d50d7f7ada2095e0bdf44")
        report = cli.replay(cli.parse_protocol_json(raw))
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["mode"], "bge")
        self.assertEqual(len(report["rows"]), 120)
        self.assertEqual(report["trial"]["model"]["calls"], 301)
        self.assertEqual(len(report["trial"]["vectors"]), 86)
        for s, hits, kept, full in (("S", 12, 35, 8), ("L", 15, 39, 9), ("F", 14, 40, 8),
                                    ("D", 17, 44, 11), ("H", 14, 45, 8)):
            stats = report["summary"][s]
            self.assertEqual((stats["hits"], stats["kept"], stats["full_queries"]),
                             (hits, kept, full))
            self.assertEqual(report["timing"][s]["warm_us"]["count"], 120)
