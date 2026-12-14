"""Public-only regression. The offline decision check cannot access the sealed examples."""

from hashlib import sha256
import unittest
from unittest.mock import patch

from scripts import aetheros_retrieval_ablation as cli


class FrozenTrialTests(unittest.TestCase):
    def test_reproduce_selection_and_adoption_without_inference_or_private_input(self):
        folder = cli.EVIDENCE
        expected = {
            "setup.json": "78a1ba47b33efcea3e9349f55e2121bca7c7ccfdc0a8c7e0ef459906fe85c08d",
            "development.json": "0e96dce6222a5f580ebdba21ac1121b5b17297c454431d0fd316847f0354ed43",
            "freeze.json": "2fb0c619aff17741132a52be710c5f7fe0871c0c4d67c641416e1d98d502411a",
            "aggregate.json": "f4079a8159a6e1afe7a6e81a1d81b1bf1e44e20caa12d2bdd70e5b0adf7b009c",
        }
        for name, signature in expected.items():
            self.assertEqual(sha256((folder / name).read_bytes()).hexdigest(), signature)
        with patch.object(cli.split, "read_private", side_effect=AssertionError), patch.object(
                cli.container, "run", side_effect=AssertionError):
            setup, dev, frozen = cli.replay(folder)
            result = cli._verify_aggregate(cli.read(folder / "aggregate.json"), frozen, "holdout")
        self.assertEqual(setup["commit"], "13a38ba8bcf4dfc24934559b531b3a2a596527de")
        self.assertEqual((dev["status"], len(dev["rows"])), ("passed", 168))
        self.assertEqual(dev["trial"]["model"]["calls"], 589)
        self.assertEqual(len(dev["trial"]["vectors"]), 86)
        old = cli.read(folder.parent / "r2-03/comparison.json")
        self.assertEqual([r for r in dev["rows"] if r["strategy"] in "SLFDH"], old["rows"])
        gates = frozen["selection"]["gates"]
        self.assertEqual([m for m, gate in gates.items() if gate["passed"]], ["L"])
        self.assertFalse(gates["D"]["latency_ok"])
        self.assertEqual(frozen["candidate"], result["decision"]["recommended"])
        self.assertEqual(result["candidate"], "L")
        self.assertEqual(result["pairs"], {"wins": 6, "ties": 4, "losses": 2, "query_regressions": 3})
        for m, hits, kept, full, both in [("S", 13, 36, 7, 3), ("L", 22, 43, 16, 6)]:
            row = result["summary"][m]
            self.assertEqual((row["hits"], row["kept"], row["full_queries"], row["full_families"]),
                             (hits, kept, full, both))
