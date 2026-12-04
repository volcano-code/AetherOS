from __future__ import annotations

from dataclasses import replace
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.ledger.models import canonical_json
from aetheros.testing.snapshot import (
    MAX_SNAPSHOT_FILE_BYTES,
    SnapshotBusy,
    SnapshotError,
    SnapshotStore,
    WorkspaceSnapshot,
)
from aetheros.workspaces.files import WorkspaceSpec


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source = self.root / "workspace"
        self.source.mkdir()
        (self.source / "app.py").write_text("answer = 42\n")
        (self.source / "tests").mkdir()
        (self.source / "tests" / "test_app.py").write_text("assert True\n")
        self.workspace = WorkspaceSpec(
            self.source, ("app.py", "tests/test_app.py"), "snapshot-test",
        )
        self.store = SnapshotStore(self.root / "snapshots")
        self.run_id = str(uuid4())

    def tearDown(self):
        self.temporary.cleanup()

    def capture(self):
        return self.store.capture(self.workspace, run_id=self.run_id)

    def manifest_path(self):
        return self.store.root / self.run_id / "manifest.json"

    def test_snapshot_binds_revision_workspace_run_and_mount_identity(self):
        expected_revision = self.store.revision_for(self.workspace)
        snapshot = self.store.capture(
            self.workspace, run_id=self.run_id, expected_revision=expected_revision,
        )
        self.assertEqual(snapshot.revision, expected_revision)
        self.assertEqual(snapshot.workspace_digest, self.workspace.digest)
        self.assertEqual(snapshot.run_id, self.run_id)
        self.assertEqual(snapshot.root, self.store.root / self.run_id / "tree")
        info = snapshot.root.stat()
        self.assertEqual((snapshot.root_device, snapshot.root_inode), (info.st_dev, info.st_ino))
        self.assertEqual(snapshot, self.store.load(self.run_id))
        self.assertEqual(snapshot, self.store.validate(snapshot))
        self.assertEqual(snapshot, WorkspaceSnapshot.from_dict(snapshot.to_dict()))
        self.assertEqual(
            snapshot.digest, hashlib.sha256(canonical_json(snapshot.to_dict()).encode()).hexdigest(),
        )
        files = {item.path: item for item in snapshot.files}
        self.assertEqual(files["app.py"].sha256, hashlib.sha256(b"answer = 42\n").hexdigest())
        self.assertEqual(files["app.py"].size, len(b"answer = 42\n"))

    def test_copy_is_independent_of_source_and_each_run_has_distinct_identity(self):
        first = self.capture()
        same = self.store.capture(self.workspace, run_id=str(uuid4()))
        self.assertEqual(first.revision, same.revision)
        self.assertNotEqual(first.digest, same.digest)
        (self.source / "app.py").write_text("answer = 43\n")
        later = self.store.capture(self.workspace, run_id=str(uuid4()))
        self.assertNotEqual(first.revision, later.revision)
        self.assertEqual((first.root / "app.py").read_text(), "answer = 42\n")
        self.assertEqual((later.root / "app.py").read_text(), "answer = 43\n")
        self.assertEqual(first, self.store.validate(first))
        self.assertNotEqual((first.root / "app.py").stat().st_ino, (self.source / "app.py").stat().st_ino)

    def test_exact_allowlist_excludes_private_and_unlisted_files(self):
        (self.source / ".env").write_text("SECRET=not-an-input\n")
        (self.source / "private.py").write_text("password = 'not-an-input'\n")
        snapshot = self.capture()
        self.assertEqual({item.path for item in snapshot.files}, {"app.py", "tests/test_app.py"})
        self.assertFalse((snapshot.root / ".env").exists())
        self.assertFalse((snapshot.root / "private.py").exists())
        self.assertFalse((snapshot.root / "manifest.json").exists())

    def test_private_metadata_and_readable_readonly_mount_tree(self):
        snapshot = self.capture()
        self.assertEqual(stat.S_IMODE(self.store.root.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(snapshot.root.parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.manifest_path().stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(snapshot.root.stat().st_mode), 0o555)
        self.assertEqual(stat.S_IMODE((snapshot.root / "tests").stat().st_mode), 0o555)
        self.assertEqual(stat.S_IMODE((snapshot.root / "app.py").stat().st_mode), 0o444)

    def test_fresh_store_instance_loads_the_same_snapshot(self):
        snapshot = self.capture()
        reopened = SnapshotStore(self.store.root)
        self.assertEqual(snapshot, reopened.load(self.run_id))

    def test_binary_and_empty_allowlisted_fixtures_are_copied_as_bytes(self):
        (self.source / "app.py").write_bytes(b"\x00\xff\x01")
        (self.source / "tests" / "test_app.py").write_bytes(b"")
        snapshot = self.capture()
        self.assertEqual((snapshot.root / "app.py").read_bytes(), b"\x00\xff\x01")
        self.assertEqual((snapshot.root / "tests" / "test_app.py").read_bytes(), b"")
        self.store.validate(snapshot)

    def test_changed_expected_revision_rejects_without_publication(self):
        revision = self.store.revision_for(self.workspace)
        (self.source / "app.py").write_text("answer = 7\n")
        with self.assertRaisesRegex(SnapshotError, "revision changed"):
            self.store.capture(self.workspace, run_id=self.run_id, expected_revision=revision)
        self.assertFalse((self.store.root / self.run_id).exists())

    def test_duplicate_run_never_overwrites_existing_snapshot(self):
        original = self.capture()
        (self.source / "app.py").write_text("answer = 7\n")
        with self.assertRaisesRegex(SnapshotError, "already has a snapshot"):
            self.capture()
        self.assertEqual(original, self.store.load(self.run_id))

    def test_rejects_noncanonical_or_traversal_run_ids(self):
        for value in ("../escape", "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA", "a" * 32, "", None, True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.store.capture(self.workspace, run_id=value)
        self.assertEqual(list(self.store.root.iterdir()), [])

    def test_store_cannot_overlap_source_workspace(self):
        inside = SnapshotStore(self.source / "private-snapshots")
        with self.assertRaisesRegex(SnapshotError, "must not overlap"):
            inside.capture(self.workspace, run_id=self.run_id)
        inner_source = self.store.root / "source"
        inner_source.mkdir()
        (inner_source / "file.py").write_text("pass\n")
        nested = WorkspaceSpec(inner_source, ("file.py",), "nested")
        with self.assertRaisesRegex(SnapshotError, "must not overlap"):
            self.store.capture(nested, run_id=self.run_id)

    def test_rejects_symlink_source_file(self):
        (self.source / "app.py").unlink()
        (self.source / "app.py").symlink_to(self.source / "tests" / "test_app.py")
        with self.assertRaises(SnapshotError):
            self.capture()

    def test_rejects_symlink_source_ancestor(self):
        outside = self.root / "outside"
        (self.source / "tests").rename(outside)
        (self.source / "tests").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(SnapshotError):
            self.capture()

    def test_rejects_hardlinked_source_file(self):
        os.link(self.source / "app.py", self.root / "hardlink.py")
        with self.assertRaisesRegex(SnapshotError, "single-link"):
            self.capture()

    def test_rejects_fifo_without_blocking(self):
        (self.source / "app.py").unlink()
        os.mkfifo(self.source / "app.py")
        with self.assertRaisesRegex(SnapshotError, "single-link"):
            self.capture()

    def test_rejects_source_root_replacement(self):
        self.source.rename(self.root / "original-workspace")
        self.source.mkdir()
        with self.assertRaisesRegex(SnapshotError, "identity changed"):
            self.capture()

    def test_rejects_store_root_replacement(self):
        self.store.root.rename(self.root / "original-snapshots")
        self.store.root.mkdir(mode=0o700)
        with self.assertRaisesRegex(SnapshotError, "identity changed"):
            self.capture()

    def test_rejects_store_symlink_and_unsafe_permissions(self):
        link = self.root / "snapshot-link"
        link.symlink_to(self.store.root, target_is_directory=True)
        with self.assertRaises(SnapshotError):
            SnapshotStore(link)
        os.chmod(self.store.root, 0o755)
        with self.assertRaisesRegex(SnapshotError, "permissions"):
            SnapshotStore(self.store.root)

    def test_rejects_file_and_total_byte_limits(self):
        (self.source / "app.py").write_bytes(b"x" * (MAX_SNAPSHOT_FILE_BYTES + 1))
        with self.assertRaisesRegex(SnapshotError, "byte limit"):
            self.capture()
        (self.source / "app.py").write_bytes(b"12345")
        (self.source / "tests" / "test_app.py").write_bytes(b"12345")
        with patch("aetheros.testing.snapshot.MAX_SNAPSHOT_BYTES", 9):
            with self.assertRaisesRegex(SnapshotError, "total byte limit"):
                self.capture()
        self.assertFalse((self.store.root / self.run_id).exists())

    def test_rejects_file_count_limit(self):
        with patch("aetheros.testing.snapshot.MAX_SNAPSHOT_FILES", 1):
            with self.assertRaisesRegex(SnapshotError, "file count"):
                self.capture()

    def test_busy_writer_blocks_capture_but_another_reader_does_not(self):
        descriptor = os.open(self.source, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(SnapshotBusy):
                self.capture()
            fcntl.flock(descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
            self.capture()
        finally:
            os.close(descriptor)

    def test_busy_store_rejects_without_blocking(self):
        descriptor = os.open(self.store.root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(SnapshotBusy):
                self.capture()
        finally:
            os.close(descriptor)

    def test_detects_source_change_between_file_reads(self):
        from aetheros.testing import snapshot as module
        original = module._read_source
        changed = False

        def mutate_after_first_read(root, path):
            nonlocal changed
            result = original(root, path)
            if not changed:
                changed = True
                (self.source / "app.py").write_text("changed during capture\n")
            return result

        with patch.object(module, "_read_source", side_effect=mutate_after_first_read):
            with self.assertRaisesRegex(SnapshotError, "changed during capture"):
                self.capture()
        self.assertFalse((self.store.root / self.run_id).exists())

    def test_detects_snapshot_content_tampering(self):
        snapshot = self.capture()
        path = snapshot.root / "app.py"
        path.chmod(0o600)
        path.write_bytes(b"answer = 43\n")
        path.chmod(0o444)
        with self.assertRaisesRegex(SnapshotError, "digest mismatch"):
            self.store.validate(snapshot)

    def test_detects_snapshot_permission_drift(self):
        snapshot = self.capture()
        (snapshot.root / "app.py").chmod(0o644)
        with self.assertRaisesRegex(SnapshotError, "permissions"):
            self.store.load(self.run_id)

    def test_detects_extra_tree_entries_including_empty_directories(self):
        snapshot = self.capture()
        snapshot.root.chmod(0o755)
        (snapshot.root / "unexpected").mkdir(mode=0o555)
        snapshot.root.chmod(0o555)
        with self.assertRaisesRegex(SnapshotError, "unexpected entries|differs from its manifest"):
            self.store.validate(snapshot)

    def test_rejects_missing_snapshot_file(self):
        snapshot = self.capture()
        snapshot.root.chmod(0o755)
        (snapshot.root / "app.py").unlink()
        snapshot.root.chmod(0o555)
        with self.assertRaises(SnapshotError):
            self.store.validate(snapshot)

    def test_rejects_relocated_tree_even_with_identical_contents(self):
        snapshot = self.capture()
        snapshot.root.rename(snapshot.root.parent / "old-tree")
        shutil.copytree(snapshot.root.parent / "old-tree", snapshot.root)
        # Remove the old tree from the run directory so the inode check, rather
        # than the closed outer-directory schema, is what detects replacement.
        (snapshot.root.parent / "old-tree").chmod(0o755)
        (snapshot.root.parent / "old-tree").rename(self.root / "old-tree")
        with self.assertRaisesRegex(SnapshotError, "tree identity changed"):
            self.store.validate(snapshot)

    def test_rejects_symlink_and_hardlink_inside_published_tree(self):
        snapshot = self.capture()
        snapshot.root.chmod(0o755)
        path = snapshot.root / "app.py"
        path.unlink()
        path.symlink_to(self.source / "app.py")
        snapshot.root.chmod(0o555)
        with self.assertRaises(SnapshotError):
            self.store.validate(snapshot)
        snapshot.root.chmod(0o755)
        path.unlink()
        os.link(self.source / "app.py", path)
        path.chmod(0o444)
        snapshot.root.chmod(0o555)
        with self.assertRaisesRegex(SnapshotError, "single-link"):
            self.store.validate(snapshot)

    def test_closed_manifest_rejects_tampering_duplicates_and_noncanonical_json(self):
        self.capture()
        path = self.manifest_path()
        original = path.read_bytes()
        value = json.loads(original)
        cases = [
            original.replace(b'"version":1', b'"version":1,"version":1'),
            json.dumps(value, indent=2).encode(),
            original.replace(b'"version":1', b'"version":2'),
        ]
        for raw in cases:
            with self.subTest(raw=raw[:40]):
                path.write_bytes(raw)
                with self.assertRaisesRegex(SnapshotError, "schema validation"):
                    self.store.load(self.run_id)
        path.write_bytes(original)
        self.store.load(self.run_id)

    def test_descriptor_validation_rejects_wrong_fields_and_mutable_identity(self):
        snapshot = self.capture()
        with self.assertRaises(ValueError):
            WorkspaceSnapshot.from_dict(snapshot.to_dict() | {"extra": True})
        with self.assertRaises(ValueError):
            WorkspaceSnapshot.from_dict(snapshot.to_dict() | {"version": True})
        with self.assertRaises(ValueError):
            replace(snapshot, revision="f" * 64)
        with self.assertRaisesRegex(SnapshotError, "published descriptor"):
            self.store.validate(replace(snapshot, workspace_digest="f" * 64))

    def test_manifest_and_run_permissions_remain_private(self):
        self.capture()
        self.manifest_path().chmod(0o644)
        with self.assertRaisesRegex(SnapshotError, "permissions"):
            self.store.load(self.run_id)
        self.manifest_path().chmod(0o600)
        self.manifest_path().parent.chmod(0o755)
        with self.assertRaisesRegex(SnapshotError, "permissions"):
            self.store.load(self.run_id)

    def test_final_directory_fsync_failure_is_not_acknowledged_or_overwritten(self):
        original = os.fsync

        def fail_publication_sync(descriptor):
            info = os.fstat(descriptor)
            if (
                (info.st_dev, info.st_ino) == self.store._root_identity
                and (self.store.root / self.run_id).exists()
            ):
                raise OSError("simulated publication fsync failure")
            return original(descriptor)

        with patch("aetheros.testing.snapshot.os.fsync", side_effect=fail_publication_sync):
            with self.assertRaises(SnapshotError):
                self.capture()
        # Publication may have happened. A retry cannot overwrite those bytes.
        self.store.load(self.run_id)
        with self.assertRaisesRegex(SnapshotError, "already has a snapshot"):
            self.capture()


if __name__ == "__main__":
    unittest.main()
