"""The encoder must use the locally selected weights and never follow another service."""

from hashlib import sha256
from http.client import IncompleteRead
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.ci import paired_bge as bge


class EncoderTests(unittest.TestCase):
    def test_verified_files_reject_changed_or_missing_layers(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            p = root / "layer"
            with patch.object(bge, "MODEL_FILES", {"layer": sha256(b"valid").hexdigest()}):
                with self.assertRaises((OSError, ValueError)):
                    bge.verify(root)
                p.write_bytes(b"valid")
                bge.verify(root)
                p.write_bytes(b"other")
                with self.assertRaises(ValueError):
                    bge.verify(root)

    def test_vectors_must_match_the_model_and_the_entire_batch(self):
        valid = [1.0] + [0.0] * 1023
        data = {"model": "bge-m3:latest", "embeddings": [valid]}
        self.assertEqual(bge.vectors(data, 1), [valid])
        for invalid in ([0.0]*1024, [1.0], [True]+valid[1:], valid[1:]+[float("nan")],
                        [float("inf")]+valid[1:], ["1"]+valid[1:]):
            with self.assertRaises(ValueError):
                bge.vectors(dict(data, embeddings=[invalid]), 1)
        with self.assertRaises(ValueError):
            bge.vectors(data, 2)
        with self.assertRaises(ValueError):
            bge.vectors(dict(data, model="unapproved"), 1)

    def test_local_copies_are_replayable_but_query_inference_is_never_cached(self):
        v = [0.0] * 1023 + [1.0]
        calls = []

        def send(path, payload):
            calls.append((path, payload))
            return {"model": "bge-m3:latest", "embeddings": [v]}

        client = bge.Encoder()
        with patch.object(bge, "rpc", side_effect=send):
            client(["sample"])
            client(["sample"])
        self.assertEqual(len(calls), 2)
        self.assertEqual([p for p, _ in calls], ["/api/embed"] * 2)
        self.assertEqual(calls[0][1], {
            "model": "bge-m3:latest", "input": ["sample"], "truncate": False,
            "options": {"num_thread": 8, "num_gpu": 0, "num_ctx": 2048},
        })
        self.assertEqual(client.calls, 2)
        self.assertEqual(client.texts, 2)
        self.assertEqual(len(client.snapshot), 1)
        self.assertEqual(bge.recover(client.snapshot, ["sample"]), [v])
        with self.assertRaises(ValueError):
            bge.recover(client.snapshot, ["missing"])
        with self.assertRaises(ValueError):
            bge.recover(dict.fromkeys(client.snapshot, "bad"), ["sample"])

    def test_suspicious_responses_never_trigger_a_second_request(self):
        for status, body in ((302, b""), (500, b""), (200, b"x" * (1024**2 + 1)),
                             (200, b'{"a":0,"a":1}'), (200, b'{"a":NaN}')):
            with patch.object(bge, "HTTPConnection") as create:
                response = create.return_value.getresponse.return_value
                response.status, response.read.return_value = status, body
                with self.assertRaises(ValueError):
                    bge.rpc("/api/embed", {"input": ["x"]})
                self.assertEqual(create.call_args.args, ("127.0.0.1", 11434))
                self.assertEqual(create.return_value.request.call_count, 1)
                self.assertIn("x", json.loads(create.return_value.request.call_args.args[2])["input"])

    def test_non_object_and_broken_http_are_rejected_as_encoder_errors(self):
        with self.assertRaises(ValueError):
            bge.vectors([], 1)
        with patch.object(bge, "HTTPConnection") as create:
            create.return_value.getresponse.return_value.read.side_effect = IncompleteRead(b"abc")
            with self.assertRaises(ValueError):
                bge.rpc("/api/embed", {"input": ["x"]})
