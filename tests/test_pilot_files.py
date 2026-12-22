"""The approved local batch must still have exactly its original files."""

import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aetheros.history.pilot_files import verify_files


def digest(data):
    return hashlib.sha256(data).hexdigest()


def save(path, data):
    path.write_bytes((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode())


class FrozenPilotFilesTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.folder = self.base / "batch"
        self.folder.mkdir()
        self.proposed = self.folder / "alpha"
        self.stopped = self.folder / "beta"
        protocol = {"tasks": []}
        self.batch = {"protocol": protocol, "proposals": []}
        for name, status, count in (
            ("alpha", "proposed", 2),
            ("beta", "stopped", 1),
            ("gamma", "invalid_edit", 2),
        ):
            slot = self.folder / name
            slot.mkdir()
            protocol["tasks"].append({"id": name})
            row = {"id": name, "status": status, "turns": []}
            for number in range(1, count + 1):
                marker = digest(f"{name}-{number}".encode())
                turn = {"response": f"离线样例 {number}", "prompt_sha256": marker}
                row["turns"].append(turn)
                (slot / f"turn-{number}.started").write_bytes(marker.encode())
                save(slot / f"turn-{number}.json", turn)
            if status == "proposed":
                data = b"fixture patch\n"
                row["patch_sha256"] = digest(data)
                (slot / "fix.patch").write_bytes(data)
            save(slot / "proposal.json", row)
            self.batch["proposals"].append(row)
        save(self.folder / "protocol.json", protocol)
        save(self.folder / "frozen.json", self.batch)

    def test_unmodified_folder_matches_and_readback_is_repeatable(self):
        verify_files(self.folder, self.batch)
        verify_files(self.folder, self.batch)

    def test_remove_or_append_to_each_original_file(self):
        for path in self.folder.rglob("*"):
            if path.is_file():
                with self.subTest(path=path.relative_to(self.folder)):
                    original = path.read_bytes()
                    path.unlink()
                    with self.assertRaises(ValueError):
                        verify_files(self.folder, self.batch)
                    path.write_bytes(bytes([original[0] ^ 1]) + original[1:])
                    with self.assertRaises(ValueError):
                        verify_files(self.folder, self.batch)
                    path.write_bytes(original + b" ")
                    with self.assertRaises(ValueError):
                        verify_files(self.folder, self.batch)
                    path.write_bytes(original)

    def test_extra_files_including_orphan_attempt_or_patch(self):
        for path in (
            self.folder / "unexpected",
            self.stopped / "turn-2.started",
            self.stopped / "fix.patch",
            self.proposed / "turn-3.json",
        ):
            with self.subTest(path=path):
                path.touch()
                with self.assertRaises(ValueError):
                    verify_files(self.folder, self.batch)
                path.unlink()

    def test_deny_links_even_when_contents_match(self):
        for path in (self.proposed / "fix.patch", self.stopped, self.folder):
            with self.subTest(path=path):
                saved = self.base / "original"
                path.rename(saved)
                path.symlink_to(saved)
                with self.assertRaises(ValueError):
                    verify_files(self.folder, self.batch)
                path.unlink()
                saved.rename(path)
        os.link(self.folder / "protocol.json", self.base / "alias")
        with self.assertRaises(ValueError):
            verify_files(self.folder, self.batch)

    def test_fifo_is_rejected_before_read(self):
        path = self.stopped / "proposal.json"
        path.unlink()
        os.mkfifo(path)
        with self.assertRaises(ValueError):
            verify_files(self.folder, self.batch)

    def test_no_implicit_success_for_empty_or_incomplete_turns(self):
        row = self.batch["proposals"][1]
        row.update(status="inference_error", turns=[])
        for file in self.stopped.glob("turn-*"):
            file.unlink()
        save(self.folder / "frozen.json", self.batch)
        save(self.stopped / "proposal.json", row)
        with self.assertRaises(ValueError):
            verify_files(self.folder, self.batch)
