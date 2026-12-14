"""Replay the earlier public vectors as a deterministic fixture for all seven routes."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import aetheros_retrieval_ablation as cli
from scripts.ci import paired_bge as bge


class AblationReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        old = cli.read(cli.ROOT / "docs/evidence/r2-03/comparison.json")
        runtime = dict(old["runtime"], worker_sha256=cli.container.worker_digest(cli.container.ABLATION))
        cls.setup = cli._setup("a"*40, "fixture", "3.12.0", runtime)
        cls.trial = deepcopy(old["trial"])
        vectors = cls.trial["vectors"]
        raw = cli.worker.measure(json.loads(cli.report.payload(cli.report.development())),
                                 cli.worker.ALL, lambda texts: bge.recover(vectors, texts))
        for slots in raw["slots"]:
            for slot in slots.values():
                slot["ns"] = [1000] * 6
        cls.trial.update(raw)
        cls.trial["model"].update(calls=589, texts=638)
        cls.record = cli._record(cls.setup, cls.trial)

    def test_full_development_without_model_or_private_bytes(self):
        self.assertEqual(len(self.record["rows"]), 168)
        self.assertEqual(self.record["selection"]["candidate"], "D")
        with TemporaryDirectory() as d, patch.object(cli.split, "read_private",
                                                    side_effect=AssertionError):
            folder = Path(d)
            frozen = cli.freeze(self.setup, self.record)
            for name, item in zip(cli.INPUTS, (self.setup, self.record, frozen), strict=True):
                cli._save(folder / name, item)
            self.assertEqual(cli.replay(folder)[2], frozen)
            path = folder / "freeze.json"
            path.unlink()
            cli._save(path, dict(frozen, candidate="H"))
            with self.assertRaises(ValueError):
                cli.replay(folder)

    def test_changed_setup_extra_vectors_swapped_order_and_false_latency_blocked(self):
        for fault in ("host", "threshold", "worker", "vector", "rank", "timing"):
            trial, setup = deepcopy(self.trial), deepcopy(self.setup)
            if fault == "host":
                setup["host_sha256"] = "0"*64
            elif fault == "threshold":
                setup["gate"]["p95_us_max"] += 1
            elif fault == "worker":
                setup["runtime"]["worker_sha256"] = "b"*64
            elif fault == "vector":
                trial["vectors"]["unrequested"] = "not recorded"
            elif fault == "rank":
                trial["slots"][2]["E"]["digest"] = "0"*64
            else:
                trial["slots"][0]["P"]["ns"].pop()
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                cli._record(setup, trial)

    def test_no_opening_after_unfrozen_code_change_or_no_challenger(self):
        with patch.object(cli, "replay", return_value=(self.setup, self.record, {})), patch.object(
                cli.v2, "_commit", return_value="b"*40), patch.object(
                cli.subprocess, "check_output", side_effect=["a"*40, "scripts/ci/paired_judge.py"]), patch.object(
                cli, "_claim") as claim:
            with self.assertRaises(ValueError):
                cli.holdout(Path("dummy"))
            claim.assert_not_called()
        with self.assertRaises(ValueError):
            cli._ready(self.setup, {"candidate": "S"})
