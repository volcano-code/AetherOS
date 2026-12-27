"""Require every frozen input, including failed locations and non-passing candidates."""

import unittest
from copy import deepcopy

from aetheros.history import study_protocol as sp
from aetheros.history.twenty import load
from aetheros.history.admit_runner import fingerprint


class ReplayLatency(unittest.TestCase):
    def setUp(self):
        from aetheros.history import development_latency as lat

        self.lat = lat
        self.batch = load(sp.EV / "frozen.json")
        self.rows = {}
        for k, item in self.batch["records"].items():
            arm = item["audit"]["arms"]["agent"]
            self.rows[k] = {}
            for mode in lat.MODES:
                self.rows[k][mode] = dict(
                    decision=fingerprint(arm["decision"]),
                    status=arm["status"],
                    passes=len(arm["turns"]),
                    index_ms=25 if mode == "cold" else 1,
                    probe_ms=2,
                    read_ms=3,
                    candidate_ms=4,
                    verify_ms=1,
                    wall_ms=40 if mode == "cold" else 16,
                    misses={"cold": 1, "documents": 0, "memory": 0}[mode],
                    batches=int(mode != "memory"),
                    cosine_delta=0,
                    source=lat.identity(),
                )

    def test_matched_quantiles_and_separate_model_cost(self):
        v = self.lat.summarize(self.batch, self.rows)
        self.assertEqual(v["n"], 12)
        self.assertEqual(v["proposal"], 10)
        self.assertEqual(v["modes"]["cold"]["elapsed"]["p50"], 40)
        self.assertEqual(v["modes"]["memory"]["elapsed"]["p95"], 16)
        self.assertEqual(v["replay_reduction_pct"], 60.0)
        self.assertEqual(set(v["failed"]), {"E02", "E10"})
        self.assertGreater(v["modes"]["memory"]["estimated"]["p50"], 16)

    def test_mixing_inputs_relabeling_a_miss_or_hiding_a_nonpassing_row_is_rejected(self):
        for replace in (
            lambda r: r.pop("E02"),
            lambda r: r["E03"].pop("cold"),
            lambda r: r["E01"]["memory"].update(misses=1),
            lambda r: r["E10"]["cold"].update(status="public_pass"),
            lambda r: r["E05"]["documents"].update(decision="0" * 64),
            lambda r: r["E06"]["documents"].update(passes=0),
            lambda r: r["E12"]["memory"].update(wall_ms=1),
        ):
            data = deepcopy(self.rows)
            replace(data)
            with self.assertRaises(ValueError):
                self.lat.summarize(self.batch, data)
