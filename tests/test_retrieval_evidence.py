"""Exercise verification with independent copies, never changing the published evidence."""

from hashlib import sha256
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from scripts import aetheros_retrieval as retrieval
from scripts import verify_retrieval_evidence as evidence

OFFICIAL = Path(__file__).resolve().parents[1] / "docs/evidence/phase1-10"


class RetrievalEvidence(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = shutil.copytree(OFFICIAL, root / "evidence")
        self.manifest = self.folder / "verification.json"
        self.record = self.folder / "comparison.json"

    def test_official_record(self):
        self.assertEqual(evidence.verify_retrieval(self.folder), {
            "status": "passed",
            "commit": "ca91164e61106fdb2b3991e6a3146d23bba6c24d",
            "sha256": "aa8d481c7c12a6fe37cfe6bbb0ef6d160c8f5c8633379119a124b66b5df6c077",
            "calls": 106, "matched": 106, "searches": 30, "reads": 76,
        })
        self.assertEqual(evidence.load_verified(self.folder), json.loads(self.record.read_bytes()))

    def test_replaced_report_and_manifest(self):
        report = self.folder / "report.html"
        report.write_text("replacement", encoding="utf-8")
        data = json.loads(self.manifest.read_bytes())
        data["sha256"]["report.html"] = sha256(report.read_bytes()).hexdigest()
        self.manifest.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(ValueError):
            evidence.load_verified(self.folder)
        self.assertEqual(evidence.verify_retrieval(self.folder), {"status": "failed"})

    def test_bounded_strict_inputs(self):
        for name, limit in (("verification.json", 64), ("comparison.json", 512),
                            ("report.html", 512), ("preview.png", 1024)):
            path = self.folder / name
            original = path.read_bytes()
            with self.subTest(name=name):
                path.unlink()
                self.assertEqual(evidence.verify_retrieval(self.folder), {"status": "failed"})
                path.symlink_to(OFFICIAL / name)
                self.assertEqual(evidence.verify_retrieval(self.folder), {"status": "failed"})
                path.unlink()
                path.write_bytes(b"x" * (limit * 1024 + 1))
                self.assertEqual(evidence.verify_retrieval(self.folder), {"status": "failed"})
                path.write_bytes(original)
        alias = self.folder.parent / "alias"
        alias.symlink_to(self.folder, target_is_directory=True)
        self.assertEqual(evidence.verify_retrieval(alias), {"status": "failed"})

    def test_even_a_repinned_manifest_requires_strict_fields_and_matching_identity(self):
        # Exercise the inner checks independently of the outer digest pin.
        original = self.manifest.read_bytes()
        for key in ("commit", "hermes_gitlink", "image_id", "sha256", "extra", "duplicate"):
            data = json.loads(original)
            if key in data["source"]:
                data["source"][key] = "d" * 40
            elif key == "extra":
                data["sha256"]["other"] = "e" * 64
            elif key == "duplicate":
                self.manifest.write_bytes(b'{"version":1,' + original[1:])
            else:
                data[key] = []
            if key != "duplicate":
                self.manifest.write_text(json.dumps(data), encoding="utf-8")
            digest = sha256(self.manifest.read_bytes()).hexdigest()
            with self.subTest(key=key), patch.object(evidence, "MANIFEST_SHA256", digest):
                self.assertEqual(evidence.verify_retrieval(self.folder), {"status": "failed"})

    def test_replay_is_required(self):
        with patch.object(retrieval, "replay", side_effect=ValueError("PRIVATE_FAILURE")):
            self.assertEqual(evidence.verify_retrieval(self.folder), {"status": "failed"})

    def test_mismatched_measurement(self):
        report = evidence.load_verified(self.folder)
        report["records"][0]["mcp_ns"] += 1
        with self.assertRaises(ValueError):
            retrieval.replay(report)

    def test_modified_assets_are_rejected_individually(self):
        for name in ("comparison.json", "report.html", "preview.png"):
            path = self.folder / name
            raw = path.read_bytes()
            with self.subTest(name=name):
                path.write_bytes(raw + b" ")
                self.assertEqual(evidence.verify_retrieval(self.folder), {"status": "failed"})
                path.write_bytes(raw)
