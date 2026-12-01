from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
import unittest
from unittest.mock import patch

from aetheros.workspaces import (
    MAX_TEXT_BYTES,
    ScopedWorkspace,
    WorkspaceEdit,
    WorkspaceRejected,
    WorkspaceSpec,
    validate_workspace_arguments,
)


@unittest.skipUnless(os.name == "posix", "POSIX directory-fd backend")
class WorkspaceFileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / "workspace"
        self.root.mkdir()
        (self.root / "src").mkdir()
        self.target = self.root / "src" / "main.py"
        self.target.write_text("def answer():\n    return 41\n", encoding="utf-8")
        self.spec = WorkspaceSpec(self.root, ("src/main.py",), "workspace-test")
        self.workspace = ScopedWorkspace(self.spec)

    def tearDown(self):
        self.temp.cleanup()

    def proposal(self, replacement="def answer():\n    return 42\n"):
        preview = self.workspace.preview("src/main.py", replacement)
        return preview, {"workspace_digest": self.spec.digest, "edit": preview.edit.to_dict()}

    def assert_rejected(self, value, code):
        self.assertEqual(value, {
            "status": "rejected", "code": code, "workspace_digest": self.spec.digest,
        })

    def test_preview_is_reviewable_immutable_and_has_exact_byte_digests(self):
        before = self.target.read_bytes()
        preview, arguments = self.proposal()
        self.assertIn("--- a/src/main.py\n", preview.unified_diff)
        self.assertIn("-    return 41\n", preview.unified_diff)
        self.assertIn("+    return 42\n", preview.unified_diff)
        self.assertEqual(preview.before_digest, hashlib.sha256(before).hexdigest())
        self.assertEqual(preview.after_digest,
                         hashlib.sha256(preview.edit.replacement.encode()).hexdigest())
        self.assertEqual(self.target.read_bytes(), before)
        with self.assertRaises(FrozenInstanceError):
            preview.edit.replacement = "unapproved"
        validate_workspace_arguments(arguments)

    def test_apply_replaces_one_existing_file_and_preserves_ordinary_mode(self):
        self.target.chmod(0o640)
        (self.root / "untouched.txt").write_text("leave me", encoding="utf-8")
        preview, arguments = self.proposal()
        result = self.workspace.apply(arguments)
        self.assertEqual(result, {
            "status": "applied", "path": "src/main.py",
            "before_digest": preview.before_digest, "after_digest": preview.after_digest,
            "workspace_digest": self.spec.digest,
        })
        self.assertEqual(self.target.read_text(), preview.edit.replacement)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o640)
        self.assertEqual((self.root / "untouched.txt").read_text(), "leave me")
        self.assertEqual(list(self.root.rglob(".aetheros-*.tmp")), [])

    def test_same_revision_cannot_overwrite_a_newer_edit(self):
        _, arguments = self.proposal()
        self.target.write_text("human edited this\n", encoding="utf-8")
        self.assert_rejected(self.workspace.apply(arguments), "stale_revision")
        self.assertEqual(self.target.read_text(), "human edited this\n")

    def test_repeating_completed_replacement_is_stale(self):
        _, arguments = self.proposal()
        self.assertEqual(self.workspace.apply(arguments)["status"], "applied")
        self.assert_rejected(self.workspace.apply(arguments), "stale_revision")

    def test_exact_allowlist_rejects_another_existing_file(self):
        other = self.root / "other.py"
        other.write_text("original", encoding="utf-8")
        edit = WorkspaceEdit("other.py", hashlib.sha256(other.read_bytes()).hexdigest(), "replacement")
        arguments = {"workspace_digest": self.spec.digest, "edit": edit.to_dict()}
        self.assert_rejected(self.workspace.apply(arguments), "path_not_allowed")
        self.assertEqual(other.read_text(), "original")

    def test_unsafe_or_ambiguous_paths_are_rejected(self):
        for path in (
            "../outside.py", "/tmp/outside.py", "src/../main.py", "src//main.py",
            "src/./main.py", "src\\main.py", ".git/config", ".env", "src/.env",
            "src/main.py\n", "src/ｍain.py", "",
        ):
            with self.subTest(path=path):
                with self.assertRaises(WorkspaceRejected):
                    WorkspaceSpec(self.root, (path,), "unsafe")
                with self.assertRaises(WorkspaceRejected):
                    self.workspace.preview(path, "replacement")

    def test_missing_target_is_not_created(self):
        _, arguments = self.proposal()
        self.target.unlink()
        self.assert_rejected(self.workspace.apply(arguments), "missing_file")
        self.assertFalse(self.target.exists())
        self.assertEqual(list(self.root.rglob(".aetheros-*.tmp")), [])

    def test_final_symlink_cannot_read_or_replace_an_external_file(self):
        _, arguments = self.proposal()
        outside = self.base / "private.txt"
        outside.write_text("outside-secret", encoding="utf-8")
        self.target.unlink()
        self.target.symlink_to(outside)
        with self.assertRaises(WorkspaceRejected) as caught:
            self.workspace.preview("src/main.py", "replacement")
        self.assertNotIn("outside-secret", str(caught.exception))
        self.assert_rejected(self.workspace.apply(arguments), "unsafe_file")
        self.assertEqual(outside.read_text(), "outside-secret")
        self.assertTrue(self.target.is_symlink())

    def test_directory_symlink_is_not_followed(self):
        _, arguments = self.proposal()
        old_src = self.base / "outside-src"
        (self.root / "src").rename(old_src)
        (self.root / "src").symlink_to(old_src, target_is_directory=True)
        self.assert_rejected(self.workspace.apply(arguments), "unsafe_path")
        self.assertIn("41", (old_src / "main.py").read_text())

    def test_symlink_root_or_ancestor_is_rejected_during_admission(self):
        link = self.base / "linked-root"
        link.symlink_to(self.root, target_is_directory=True)
        for root in (link, link / "src"):
            with self.subTest(root=root):
                with self.assertRaises(WorkspaceRejected):
                    WorkspaceSpec(root, ("main.py",), "symlink-root")

    def test_hardlinked_target_is_rejected(self):
        _, arguments = self.proposal()
        outside = self.base / "outside-link.py"
        os.link(self.target, outside)
        self.assert_rejected(self.workspace.apply(arguments), "unsafe_file")
        self.assertEqual(outside.read_bytes(), self.target.read_bytes())
        with self.assertRaises(WorkspaceRejected):
            self.workspace.preview("src/main.py", "replacement")

    def test_fifo_target_is_refused_without_blocking(self):
        _, arguments = self.proposal()
        self.target.unlink()
        os.mkfifo(self.target)
        self.assert_rejected(self.workspace.apply(arguments), "unsafe_file")

    def test_deserialization_retains_root_identity_instead_of_repinning(self):
        _, arguments = self.proposal()
        descriptor = json.loads(json.dumps(self.spec.to_dict()))
        old_root = self.base / "old-workspace"
        self.root.rename(old_root)
        self.root.mkdir()
        (self.root / "src").mkdir()
        self.target.write_text("def answer():\n    return 41\n", encoding="utf-8")
        reconstructed = WorkspaceSpec.from_dict(descriptor)
        self.assertEqual(reconstructed.to_dict(), descriptor)
        self.assertEqual(reconstructed.digest, self.spec.digest)
        self.assertNotEqual(reconstructed.root_inode, self.root.stat().st_ino)
        self.assert_rejected(ScopedWorkspace(reconstructed).apply(arguments), "workspace_changed")
        self.assertIn("41", self.target.read_text())
        self.assertIn("41", (old_root / "src/main.py").read_text())

    def test_manifest_grants_exact_files_without_process_or_network_capabilities(self):
        manifest = self.spec.manifest
        self.assertEqual(manifest.filesystem_read, (str(self.target),))
        self.assertEqual(manifest.filesystem_write, (str(self.target),))
        self.assertEqual(manifest.network_hosts, ())
        self.assertEqual(manifest.commands, ())
        self.assertEqual(manifest.secrets, ())
        self.assertFalse(manifest.model_access)
        self.assertFalse(manifest.child_agents)

    def test_wrong_workspace_digest_never_touches_target(self):
        _, arguments = self.proposal()
        before = self.target.read_bytes()
        arguments["workspace_digest"] = "0" * 64
        self.assert_rejected(self.workspace.apply(arguments), "workspace_mismatch")
        self.assertEqual(self.target.read_bytes(), before)

    def test_argument_and_transport_validation_is_strict(self):
        _, valid = self.proposal()
        variants = [
            {**valid, "command": "ignored authority"},
            {**valid, "workspace_digest": True},
            {**valid, "edit": {**valid["edit"], "extra": "not allowed"}},
            {**valid, "edit": {**valid["edit"], "expected_sha256": "bad"}},
            {**valid, "edit": {**valid["edit"], "replacement": b"bytes"}},
        ]
        for arguments in variants:
            with self.subTest(arguments=arguments):
                self.assert_rejected(self.workspace.apply(arguments), "invalid_arguments")
        descriptor = self.spec.to_dict()
        for bad in (
            {**descriptor, "root_inode": True},
            {**descriptor, "root_device": -1},
            {**descriptor, "version": True},
            {**descriptor, "root": "relative"},
            {**descriptor, "extra": "ignored"},
        ):
            with self.subTest(descriptor=bad):
                with self.assertRaises((TypeError, ValueError)):
                    WorkspaceSpec.from_dict(bad)

    def test_text_size_utf8_and_binary_constraints(self):
        for replacement in ("a" * (MAX_TEXT_BYTES + 1), "你" * (MAX_TEXT_BYTES // 3 + 1),
                            "bad\x00text", "escape\x1b[31m", "\ud800"):
            with self.subTest(replacement_length=len(replacement)):
                with self.assertRaises(WorkspaceRejected):
                    self.workspace.preview("src/main.py", replacement)
        for original in (b"\xff\xfe", b"a\x00b", b"a" * (MAX_TEXT_BYTES + 1)):
            self.target.write_bytes(original)
            with self.subTest(original_length=len(original)):
                with self.assertRaises(WorkspaceRejected):
                    self.workspace.preview("src/main.py", "replacement")

    def test_empty_files_and_missing_terminal_newline_have_honest_previews(self):
        self.target.write_text("old", encoding="utf-8")
        preview, arguments = self.proposal("new")
        self.assertIn("-old\n\\ No newline at end of file\n", preview.unified_diff)
        self.assertIn("+new\n\\ No newline at end of file\n", preview.unified_diff)
        self.assertEqual(self.workspace.apply(arguments)["status"], "applied")
        _, empty = self.proposal("")
        self.assertEqual(self.workspace.apply(empty)["status"], "applied")
        self.assertEqual(self.target.read_bytes(), b"")
        _, back = self.proposal("restored\n")
        self.assertEqual(self.workspace.apply(back)["status"], "applied")

    def test_concurrent_cooperative_writers_apply_only_one_revision(self):
        _, first = self.proposal("first\n")
        _, second = self.proposal("second\n")
        barrier = threading.Barrier(2)

        def invoke(arguments):
            barrier.wait(timeout=5)
            return ScopedWorkspace(WorkspaceSpec.from_dict(self.spec.to_dict())).apply(arguments)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(invoke, (first, second)))
        self.assertEqual(sum(result["status"] == "applied" for result in results), 1)
        rejected = next(result for result in results if result["status"] == "rejected")
        self.assertIn(rejected["code"], {"stale_revision", "workspace_busy"})
        self.assertIn(self.target.read_text(), {"first\n", "second\n"})
        self.assertEqual(list(self.root.rglob(".aetheros-*.tmp")), [])

    def test_recheck_detects_file_changed_between_read_and_replace(self):
        _, arguments = self.proposal()
        original_read = self.workspace._read
        reads = 0

        def change_before_second_read(parent_fd, name):
            nonlocal reads
            reads += 1
            if reads == 2:
                self.target.write_text("interleaved human change\n", encoding="utf-8")
            return original_read(parent_fd, name)

        with patch.object(self.workspace, "_read", side_effect=change_before_second_read):
            self.assert_rejected(self.workspace.apply(arguments), "stale_revision")
        self.assertEqual(self.target.read_text(), "interleaved human change\n")
        self.assertEqual(list(self.root.rglob(".aetheros-*.tmp")), [])

    def test_failure_after_rename_propagates_instead_of_claiming_no_effect(self):
        preview, arguments = self.proposal()
        original_fsync = os.fsync

        def fail_directory_sync(descriptor):
            if stat.S_ISDIR(os.fstat(descriptor).st_mode):
                raise OSError("synthetic directory fsync loss")
            return original_fsync(descriptor)

        with patch("aetheros.workspaces.files.os.fsync", side_effect=fail_directory_sync):
            with self.assertRaises(OSError):
                self.workspace.apply(arguments)
        self.assertEqual(self.target.read_text(), preview.edit.replacement)
        self.assert_rejected(self.workspace.apply(arguments), "stale_revision")


if __name__ == "__main__":
    unittest.main()
