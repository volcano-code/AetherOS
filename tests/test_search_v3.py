"""R4-08 dense rank replay. Synthetic embeddings only, no external dependencies."""

from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aetheros.history import search_v3 as s


def _worker(payload):
    def embed(texts):
        axis = [1., 0.] + [0.] * (s.bge.DIMENSION - 2)
        perpendicular = [0., 1.] + [0.] * (s.bge.DIMENSION - 2)
        return [perpendicular if t.startswith("parse\n") else axis for t in texts]

    data = s.worker.measure(json.loads(payload), embed)
    return dict(data, input_sha256=sha256(payload).hexdigest(), version="1.2.3", calls=2)


class SearchV3(unittest.TestCase):
    def setUp(self):
        self.task = SimpleNamespace(
            issue="How should parse behave?", revision="a" * 40,
            files={"src/units.py": b"def parse(x): return x\ndef adjust(x): return parse(x)\n"})

    def record(self):
        with patch.object(s, "_run", side_effect=_worker) as run:
            data = s.precompute(self.task)
            run.assert_called_once()
            self.assertEqual(json.loads(run.call_args.args[0]),
                             [self.task.issue, "parse\ndef parse(x): return x",
                              "adjust\ndef adjust(x): return parse(x)"])
            return data

    def test_can_rank_without_target_or_labels_and_replay_without_encoder(self):
        record = self.record()
        self.assertEqual(record["cosines"], [0, s.worker.SCALE])
        self.assertNotIn("embeddings", record)
        self.assertNotIn("parse", json.dumps(record))
        with patch.object(s, "_run", side_effect=AssertionError("must not embed")):
            routes = s.routes(self.task, record)
            self.assertEqual(s.replay(self.task, record, k=1), routes["fused"][:1])
            for hybrid in (True, False):
                self.assertEqual(routes["hybrid" if hybrid else "bm25"],
                                 s.fs.search(self.task.files, self.task.revision,
                                             self.task.issue, k=3, hybrid=hybrid))
            self.assertEqual(routes["hybrid"][0]["symbol"], "parse")
            self.assertEqual(routes["dense"][0]["symbol"], "adjust")
            self.assertEqual(routes["fused"][0]["symbol"], "adjust")

    def test_changed_snapshot_issue_and_manifest_rejected(self):
        record = self.record()
        altered = deepcopy(self.task)
        altered.files["src/units.py"] += b"# no change to the embedding input\n"
        with self.assertRaises(ValueError):
            s.replay(altered, record)
        for key, new in [("revision", "b" * 40), ("issue", "new problem")]:
            changed = deepcopy(self.task)
            setattr(changed, key, new)
            with self.assertRaises(ValueError):
                s.replay(changed, record)
        with patch.object(s, "DEPTH", 10), self.assertRaises(ValueError):
            s.replay(self.task, record)

    def test_validate_fields_even_if_untrusted_checksum_is_recomputed(self):
        record = self.record()
        for key, value in [("cosines", [0]), ("cosines", [0, 1.0]),
                           ("cosines", [False, 2]), ("cosines", [0, s.worker.SCALE + 1]),
                           ("encode_ms", True), ("calls", 3), ("elapsed_ms", -1),
                           ("version", ""), ("vectors_sha256", "x" * 64),
                           ("input_sha256", "0" * 64), ("vectors", [])]:
            bad = dict(record, **{key: value})
            bad.pop("sha256")
            bad["sha256"] = s.fingerprint(bad)
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                s.replay(self.task, bad)
        with self.assertRaises(ValueError):
            s.replay(self.task, dict(record, cosines=[1, 2]))

    def test_unavailable_encoder_stops_without_fallback(self):
        with patch.object(s, "_run", side_effect=TimeoutError) as run:
            with self.assertRaises(TimeoutError):
                s.precompute(self.task)
            run.assert_called_once()
        with patch.object(s.container, "_mounts", return_value=({}, {"libraries": {},
                                                                      "ollama_sha256": "x"})), \
                patch.object(s.docker, "_control") as spawn, self.assertRaises(ValueError):
            s.precompute(self.task)
        spawn.assert_not_called()

    def test_invalid_inputs_stop_before_encoding(self):
        with patch.object(s, "_run") as run:
            for files in [{}, {"src/fixture.py": b"pass\n"}, {"src/test_mod.py": b"def test(): pass\n"}]:
                self.task.files = files
                with self.assertRaises(ValueError):
                    s.precompute(self.task)
            run.assert_not_called()
        for texts in (["query"], ["question", "x" * 2049], ["question", 123]):
            with self.assertRaises(ValueError):
                s.worker.measure(texts, None)

    def test_equal_rank_fusion_is_deterministic_and_capped(self):
        self.assertEqual(s._fuse([7, 2], [2, 7]), [2, 7])
        self.assertEqual(s._fuse(list(range(100)), []), list(range(s.DEPTH)))

    def test_worker_batches_and_preserves_signed_cosines(self):
        calls = []

        def embed(texts):
            calls.append(len(texts))
            return [[1. if t == "query" else -1.] + [0.] * (s.bge.DIMENSION - 1) for t in texts]

        count = s.worker.BATCH + 1
        result = s.worker.measure(["query"] + ["doc"] * count, embed)
        self.assertEqual(calls, [1, count - 1, 1])
        self.assertEqual(result["cosines"], [-s.worker.SCALE] * count)
