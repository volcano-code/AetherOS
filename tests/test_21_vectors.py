"""R4-21. A semantic route must not depend on a lexical hit or on the issuing ticket."""

from base64 import b64encode
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from aetheros.workbench import local_repository
from scripts.ci import paired_bge as bge


def snapshot(files, rev="a"):
    revision = rev * 40
    data = {name: source.encode() for name, source in files.items()}
    index = [row for k, v in data.items() for row in local_repository.functions(k, v, revision)]
    return local_repository.Repository("toy", revision, data, index, [])


def axis(i):
    row = [0.0] * 1024
    row[i] = 1.0
    return b64encode(bge.FORMAT.pack(*row)).decode()


class Encoder:
    def __init__(self):
        self.seen = []

    def __call__(self, raw):
        texts = json.loads(raw)
        self.seen.extend(texts)
        a, b = axis(0), axis(1)
        rows = [a if "parcel" in text or "cargo" in text else b for text in texts]
        return dict(input_sha256=sha256(raw).hexdigest(), version="1.0.0", rows=rows)


FILES = {
    "a.py": "def parcel_billing():\n    return 3\n",
    "b.py": "def other():\n    return 7\n",
}


class FullIndex(unittest.TestCase):
    def test_all_functions_are_seen_once_across_queries_and_unchanged_revisions(self):
        from aetheros.workbench.vector_index import VectorIndex

        encoder = Encoder()
        with TemporaryDirectory() as tmp:
            cache = Path(tmp) / "local.sqlite"
            index = VectorIndex(encoder, cache)
            data = index.score(snapshot(FILES), "cargo")
            self.assertEqual(data["cosines"], [10**9, 0])
            self.assertEqual(data["misses"], 2)
            cold = VectorIndex(encoder, cache).score(snapshot(FILES, "b"), "unrelated")
            self.assertEqual(cold["cosines"], [0, 10**9])
            self.assertEqual(cold["misses"], 0)
            self.assertEqual(len(encoder.seen), 4)
            self.assertFalse(cache.stat().st_mode & 0o077)
            self.assertNotIn(b"return 3", cache.read_bytes())
            files = {**FILES, "b.py": "def other():\n    return 'cargo'\n"}
            changed = index.score(snapshot(files, "c"), "cargo")
            self.assertEqual(changed["cosines"], [10**9, 10**9])
            self.assertEqual(changed["misses"], 1)
            self.assertNotEqual(changed["documents"], data["documents"])

    def test_cached_vectors_are_checked_before_reuse(self):
        from aetheros.workbench.vector_index import VectorIndex

        with TemporaryDirectory() as tmp:
            cache = Path(tmp) / "local.sqlite"
            index = VectorIndex(Encoder(), cache)
            index.score(snapshot(FILES), "cargo")
            db = sqlite3.connect(cache)
            with db:
                db.execute("UPDATE vectors SET row = zeroblob(4096)")
            db.close()
            with self.assertRaises(ValueError):
                index.score(snapshot(FILES), "new")

    def test_unbound_short_nonfinite_or_nonunit_replies_cannot_seed_cache(self):
        from aetheros.workbench.vector_index import VectorIndex

        for change in (
            dict(input_sha256="0" * 64),
            dict(rows=[axis(0)]),
            dict(rows=[axis(0), axis(1), axis(0), axis(1)]),
            dict(rows=["bad"] * 3),
            dict(rows=[b64encode(bge.FORMAT.pack(*([float("nan")] * 1024))).decode()] * 3),
            dict(rows=[b64encode(bytes(4096)).decode()] * 3),
        ):
            with self.subTest(kind=list(change)):

                def wrong(raw):
                    return dict(Encoder()(raw), **change)

                with self.assertRaises(ValueError):
                    VectorIndex(wrong).score(snapshot(FILES), "new")

    def test_limit_applies_to_chunks_without_excluding_late_functions(self):
        from aetheros.workbench.vector_index import VectorIndex, CHUNK

        source = "".join(f"def handle_{i}():\n    return {i}\n" for i in range(CHUNK + 4))
        index = VectorIndex(Encoder())
        repo = snapshot({"x.py": source, "y.py": FILES["a.py"]})
        result = index.score(repo, "cargo")
        self.assertEqual(result["cosines"], [0] * (CHUNK + 4) + [10**9])
        self.assertEqual(index.score(repo, "cargo")["misses"], 0)

    def test_worker_checks_batch_and_text_limits_before_responding(self):
        from scripts.aetheros_vector_worker import measure

        for texts in ([], [" "], ["é" * 1025], [["x"]], ["x"] * 513):
            with self.assertRaises(ValueError):
                measure(texts, lambda _: [])
        ok = measure(["一", "二"], lambda batch: [[1] + [0] * 1023 for _ in batch])
        self.assertEqual(ok, [axis(0), axis(0)])
        with self.assertRaises(ValueError):
            measure(["一", "二"], lambda _: [[1] + [0] * 1023])
