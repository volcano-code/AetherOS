"""A replay bundle must contain exactly the files identified by the approved report."""

from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aetheros.history.pilot_files import verify_export


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


class PilotExportTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.folder = self.base / "export"
        self.folder.mkdir()
        tasks, proposals, results = [], [], []
        for slug, license_name, status in (
            ("humanize-320", "LICENCE", "passed"),
            ("comfy-12166", "LICENSE", "passed"),
            ("comfy-12996", "LICENSE", "failed_checks"),
        ):
            patch = f"patch for {slug}\n".encode()
            licence = b"x" * (35149 if license_name == "LICENSE" else 1078)
            tasks.append(dict(id=slug, license_sha256=sha256(licence).hexdigest()))
            proposals.append(dict(id=slug, status="proposed", patch_sha256=sha256(patch).hexdigest()))
            row = dict(id=slug, status=status, note="合成回执")
            results.append(row)
            save(self.folder / (slug + ".json"), row)
            if status == "passed":
                slot = self.folder / slug
                slot.mkdir()
                (slot / "fix.patch").write_bytes(patch)
                (slot / license_name).write_bytes(licence)
        self.report = dict(frozen=dict(protocol=dict(tasks=tasks), proposals=proposals),
                           results=results)
        save(self.folder / "report.json", self.report)

    def test_two_license_formats_and_failed_task_without_patch(self):
        verify_export(self.folder, self.report)
        verify_export(self.folder, self.report)

    def test_missing_or_modified_receipts_licenses_and_patches(self):
        for path in list(self.folder.rglob("*")):
            if path.is_file():
                with self.subTest(path=path):
                    data = path.read_bytes()
                    path.unlink()
                    with self.assertRaises(ValueError):
                        verify_export(self.folder, self.report)
                    path.write_bytes(data[:-1] + b"!")
                    with self.assertRaises(ValueError):
                        verify_export(self.folder, self.report)
                    path.write_bytes(data)

    def test_undeclared_files_and_artifacts_for_failed_task(self):
        for path in (self.folder / "extra", self.folder / "humanize-320" / "LICENSE"):
            path.touch()
            with self.assertRaises(ValueError):
                verify_export(self.folder, self.report)
            path.unlink()
        failed = self.folder / "comfy-12996"
        failed.mkdir()
        (failed / "fix.patch").write_bytes(b"unverified")
        with self.assertRaises(ValueError):
            verify_export(self.folder, self.report)

    def test_no_links_or_special_files(self):
        slot = self.folder / "comfy-12166"
        for path in (self.folder, slot, slot / "LICENSE", self.folder / "comfy-12996.json"):
            saved = self.base / "original"
            path.rename(saved)
            path.symlink_to(saved)
            with self.assertRaises(ValueError):
                verify_export(self.folder, self.report)
            path.unlink()
            saved.rename(path)
        alias = self.base / "alias"
        os.link(slot / "fix.patch", alias)
        with self.assertRaises(ValueError):
            verify_export(self.folder, self.report)
        alias.unlink()
        (slot / "fix.patch").unlink()
        os.mkfifo(slot / "fix.patch")
        with self.assertRaises(ValueError):
            verify_export(self.folder, self.report)

    def test_proposals_must_still_match_receipts_in_order(self):
        self.report["frozen"]["proposals"].reverse()
        save(self.folder / "report.json", self.report)
        with self.assertRaisesRegex(ValueError, "tasks"):
            verify_export(self.folder, self.report)
