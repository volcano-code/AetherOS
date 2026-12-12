"""The isolated client image must use only reviewed distribution files."""

import base64
from hashlib import sha256
from pathlib import Path
import tempfile
import shutil
import unittest

from scripts.ci.build_retrieval import ROOT, SOURCES, source_digest, stage_wheel


class BuildTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.tree, self.out = root / "cache", root / "out"
        self.record = self.tree / "example.dist-info/RECORD"
        self.record.parent.mkdir(parents=True)
        self.script = self.tree / "source.py"
        self.script.write_text("pass")
        digest = base64.urlsafe_b64encode(sha256(b"pass").digest()).decode().rstrip("=")
        self.record.write_text(f"source.py,sha256={digest},4\nexample.dist-info/RECORD,,\n")
        self.digest = sha256(self.record.read_bytes()).hexdigest()

    def test_image_label_is_bound_to_staged_bytes(self):
        for origin, target in SOURCES.items():
            staged = self.out / target
            staged.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / origin, staged)
        self.assertEqual(source_digest(self.out), source_digest())
        staged.write_text("changed")
        self.assertNotEqual(source_digest(self.out), source_digest())

    def test_only_pinned_files_enter_image(self):
        (self.tree / "unreviewed.py").write_text("no")
        stage_wheel(self.tree, self.out, self.digest)
        self.assertEqual((self.out / "source.py").read_text(), "pass")
        self.assertFalse((self.out / "unreviewed.py").exists())

    def test_changed_cache_or_record_rejected(self):
        self.script.write_text("noop")
        with self.assertRaises(ValueError):
            stage_wheel(self.tree, self.out, self.digest)
        self.record.write_text("")
        with self.assertRaises(ValueError):
            stage_wheel(self.tree, self.out, self.digest)
