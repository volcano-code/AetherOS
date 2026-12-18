"""The public kit must stay reproducible outside the checkout, with no model or site packages."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from scripts import aetheros_r3_release as kit


class R3Release(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.digest = kit.build(self.out)
        self.demo = self.out / "demo"
        with ZipFile(self.out / kit.NAME) as archive:
            self.assertEqual(archive.namelist(), sorted((*kit.replay.ASSETS, "manifest.json")))
            archive.extractall(self.demo)
        self.pairs = self.demo / "pairs.json"

    def run_demo(self):
        return subprocess.run(
            [sys.executable, "-ISB", "demo/replay.py"],
            cwd=self.out,
            env={},
            timeout=15,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_archived_bytes_match_clean_rebuild_and_checksum(self):
        public = kit.ROOT / "releases"
        for suffix in ("", ".sha256"):
            name = kit.NAME + suffix
            self.assertEqual((self.out / name).read_bytes(), (public / name).read_bytes())
        self.assertEqual(self.digest, sha256((public / kit.NAME).read_bytes()).hexdigest())

    def test_detached_replay_and_projection(self):
        result = self.run_demo()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), kit.replay.EXPECTED)
        rows = json.loads(self.pairs.read_bytes())
        self.assertEqual(len(rows), 16)
        for row in rows:
            self.assertEqual(set(row), {"task", "arm", "matched", "total", "tokens"})
        with self.assertRaises(ValueError):
            kit.project(b'{"slots": []}')

    def test_missing_damaged_or_rehashed_inputs_fail_closed(self):
        self.pairs.write_bytes(self.pairs.read_bytes() + b" ")
        self.assertNotEqual(self.run_demo().returncode, 0)
        path = self.demo / "manifest.json"
        manifest = json.loads(path.read_bytes())
        manifest["files"]["pairs.json"] = sha256(self.pairs.read_bytes()).hexdigest()
        path.write_text(json.dumps(manifest))
        self.assertNotEqual(self.run_demo().returncode, 0)
        path.unlink()
        self.assertNotEqual(self.run_demo().returncode, 0)

    def test_rejects_missing_duplicate_reordered_or_invalid_records(self):
        rows = json.loads(self.pairs.read_bytes())
        bad = [rows[:-1], rows + rows[:1], [rows[1], rows[0], *rows[2:]]]
        for changes in (
            {"tokens": True},
            {"matched": -1},
            {"total": 0},
            {"matched": 99},
            {"total": 12},
            {"extra": 0},
            {"task": "other"},
            {"arm": "B"},
        ):
            bad.append([rows[0] | changes, *rows[1:]])
        for case in bad:
            with self.assertRaises(ValueError):
                kit.replay.summarize(case)

    def test_published_local_delivery_is_separate_from_paired_measurement(self):
        record = json.loads((kit.MEDIA / "delivery.json").read_bytes())
        self.assertEqual(record["commit"], kit.replay.SOURCE)
        self.assertEqual(record["human"]["participants"], 0)
        self.assertEqual(record["delivery"], "local_git_fixture")
        self.assertEqual(record["ledger"]["model_calls"], 1)
        self.assertEqual(record["ledger"]["usage"]["total_tokens"], 559)
        self.assertTrue(record["checks"]["clean_index"])
        for suite, size in (("development", 3), ("independent", 5)):
            grade = record["checks"][suite]
            self.assertEqual((grade["matched"], grade["total"]), (size, size))
