"""Persistent revocation and actual workspace lock ordering contracts."""

from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import select
import stat
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.effects.gateway import content_digest
from aetheros.workspaces.fencing import (
    MAX_FENCE_BYTES,
    WorkspaceFenceBusy,
    WorkspaceFenceError,
    WorkspaceFenceStore,
    WorkspaceFenceToken,
)
from aetheros.workspaces.files import ScopedWorkspace, WorkspaceSpec


@unittest.skipUnless(os.name == "posix", "POSIX fencing backend")
class WorkspaceFencingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.project = self.base / "project"
        self.project.mkdir()
        (self.project / "note.txt").write_text("before\n", encoding="utf-8")
        self.workspace = WorkspaceSpec(self.project, ("note.txt",), "fence-test")
        self.store = WorkspaceFenceStore(self.base / "private-fences")
        self.arguments_digest = content_digest({"test": "exact arguments"})
        self.token = self.store.new_token(
            self.workspace, effect_id=str(uuid4()), action_digest="sha256:" + "a" * 64,
            arguments_digest=self.arguments_digest, owner_id=str(uuid4()), epoch=1,
        )
        self.path = self.store.root / (self.token.effect_id + ".json")

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, token=None, store=None):
        (store or self.store).assert_live(
            token or self.token, self.workspace, arguments_digest=self.arguments_digest,
        )

    def test_new_token_has_no_gate_and_activation_is_idempotent(self):
        self.assertFalse(self.path.exists())
        with self.assertRaises(WorkspaceFenceError):
            self.check()
        first = self.store.issue(self.token, self.workspace)
        self.assertEqual(first, hashlib.sha256(self.path.read_bytes()).hexdigest())
        self.assertEqual(first, self.store.issue(self.token, self.workspace))
        self.check()
        self.assertEqual(stat.S_IMODE(self.store.root.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

    def test_descriptor_roundtrip_retains_identity_and_fresh_store_reads_it(self):
        self.store.issue(self.token, self.workspace)
        token = WorkspaceFenceToken.from_dict(self.token.to_dict())
        fresh = WorkspaceFenceStore.from_token(token)
        self.assertEqual(token, self.token)
        self.assertEqual(token.digest, self.token.digest)
        self.assertEqual((token.root_device, token.root_inode), self.store._root_identity)
        self.check(token, fresh)

    def test_revoke_before_issue_blocks_late_parent_activation_forever(self):
        revoked = self.store.revoke(self.token, self.workspace)
        self.assertEqual(revoked, self.store.revoke(self.token, self.workspace))
        self.assertEqual(revoked, hashlib.sha256(self.path.read_bytes()).hexdigest())
        fresh = WorkspaceFenceStore.from_token(self.token)
        with self.assertRaises(WorkspaceFenceError):
            fresh.issue(self.token, self.workspace)
        with self.assertRaises(WorkspaceFenceError):
            self.check(store=fresh)
        self.assertEqual(json.loads(self.path.read_text())["payload"]["status"], "revoked")

    def test_revocation_digest_only_acknowledges_the_exact_closed_gate(self):
        with self.assertRaises(WorkspaceFenceError):
            self.store.revocation_digest(self.token, self.workspace)
        self.store.issue(self.token, self.workspace)
        with self.assertRaises(WorkspaceFenceError):
            self.store.revocation_digest(self.token, self.workspace)
        digest = self.store.revoke(self.token, self.workspace)
        original = self.path.read_bytes()
        fresh = WorkspaceFenceStore.from_token(self.token)
        self.assertEqual(fresh.revocation_digest(self.token, self.workspace), digest)
        self.assertEqual(self.path.read_bytes(), original)
        with self.assertRaises(WorkspaceFenceError):
            fresh.revocation_digest(replace(self.token, nonce=str(uuid4())), self.workspace)
        with patch("aetheros.workspaces.fencing.os.fsync", side_effect=OSError("sync failed")):
            with self.assertRaises(WorkspaceFenceError):
                fresh.revocation_digest(self.token, self.workspace)

    def test_revocation_cannot_be_rearmed_with_another_owner_epoch_or_nonce(self):
        self.store.issue(self.token, self.workspace)
        self.store.revoke(self.token, self.workspace)
        original = self.path.read_bytes()
        for changed in (
            replace(self.token, owner_id=str(uuid4())),
            replace(self.token, epoch=2),
            replace(self.token, nonce=str(uuid4())),
            self.token,
        ):
            with self.subTest(changed=changed.digest):
                with self.assertRaises(WorkspaceFenceError):
                    self.store.issue(changed, self.workspace)
                self.assertEqual(self.path.read_bytes(), original)

    def test_active_effect_cannot_be_rebound_and_wrong_arguments_fail(self):
        self.store.issue(self.token, self.workspace)
        changed = replace(self.token, owner_id=str(uuid4()), epoch=2)
        with self.assertRaises(WorkspaceFenceError):
            self.store.issue(changed, self.workspace)
        with self.assertRaises(WorkspaceFenceError):
            self.store.revoke(changed, self.workspace)
        with self.assertRaises(WorkspaceFenceError):
            self.store.assert_live(self.token, self.workspace, arguments_digest="b" * 64)
        self.check()

    def test_worker_check_and_revoke_share_the_actual_workspace_root_lock(self):
        self.store.issue(self.token, self.workspace)
        with ScopedWorkspace(self.workspace)._parent("note.txt"):
            self.check()
            with self.assertRaises(WorkspaceFenceBusy):
                self.store.revoke(self.token, self.workspace)
            self.check()
        self.store.revoke(self.token, self.workspace)
        with ScopedWorkspace(self.workspace)._parent("note.txt"):
            with self.assertRaises(WorkspaceFenceError):
                self.check()

    @unittest.skipUnless(hasattr(os, "fork"), "real fork lock holder")
    def test_running_child_lock_prevents_fencing_confirmation_until_released(self):
        self.store.issue(self.token, self.workspace)
        ready_read, ready_write = os.pipe()
        release_read, release_write = os.pipe()
        child = os.fork()
        if child == 0:
            try:
                os.close(ready_read)
                os.close(release_write)
                with ScopedWorkspace(self.workspace)._parent("note.txt"):
                    self.check()
                    os.write(ready_write, b"ready")
                    os.read(release_read, 1)
                os._exit(0)
            except BaseException:
                os._exit(9)
        os.close(ready_write)
        os.close(release_read)
        try:
            self.assertTrue(select.select([ready_read], [], [], 5)[0])
            self.assertEqual(os.read(ready_read, 5), b"ready")
            with self.assertRaises(WorkspaceFenceBusy):
                self.store.revoke(self.token, self.workspace)
            self.assertEqual(json.loads(self.path.read_text())["payload"]["status"], "active")
        finally:
            os.write(release_write, b"1")
            os.close(release_write)
            os.close(ready_read)
            _, status = os.waitpid(child, 0)
        self.assertEqual(os.waitstatus_to_exitcode(status), 0)
        self.store.revoke(self.token, self.workspace)
        with self.assertRaises(WorkspaceFenceError):
            self.check()
        self.assertEqual((self.project / "note.txt").read_text(), "before\n")

    def test_file_and_directory_permission_drift_are_rejected_without_repair(self):
        self.store.issue(self.token, self.workspace)
        self.path.chmod(0o644)
        with self.assertRaises(WorkspaceFenceError):
            self.check()
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o644)
        self.path.chmod(0o600)
        self.store.root.chmod(0o755)
        with self.assertRaises(WorkspaceFenceError):
            self.check()
        with self.assertRaises(WorkspaceFenceError):
            WorkspaceFenceStore(self.store.root)
        self.assertEqual(stat.S_IMODE(self.store.root.stat().st_mode), 0o755)
        self.store.root.chmod(0o700)

    def test_unsafe_file_types_and_oversize_are_rejected(self):
        self.store.issue(self.token, self.workspace)
        original = self.path.read_bytes()
        self.path.unlink()
        target = self.base / "outside.json"
        target.write_bytes(original)
        target.chmod(0o600)
        for variant in ("symlink", "hardlink", "fifo", "oversize"):
            with self.subTest(variant=variant):
                if variant == "symlink":
                    self.path.symlink_to(target)
                elif variant == "hardlink":
                    os.link(target, self.path)
                elif variant == "fifo":
                    os.mkfifo(self.path, 0o600)
                else:
                    self.path.write_bytes(b"x" * (MAX_FENCE_BYTES + 1))
                    self.path.chmod(0o600)
                with self.assertRaises(WorkspaceFenceError):
                    self.check()
                with self.assertRaises(WorkspaceFenceError):
                    self.store.revoke(self.token, self.workspace)
                self.path.unlink()

    def test_missing_or_replaced_store_is_not_created_or_repinned_by_worker(self):
        self.store.issue(self.token, self.workspace)
        original = self.base / "original-fences"
        self.store.root.rename(original)
        with self.assertRaises(WorkspaceFenceError):
            WorkspaceFenceStore.from_token(self.token)
        self.assertFalse(self.store.root.exists())
        self.store.root.mkdir(mode=0o700)
        new_file = self.store.root / self.path.name
        new_file.write_bytes((original / self.path.name).read_bytes())
        new_file.chmod(0o600)
        with self.assertRaises(WorkspaceFenceError):
            WorkspaceFenceStore.from_token(self.token)
        with self.assertRaises(WorkspaceFenceError):
            self.store.revoke(self.token, self.workspace)

    def test_symlink_store_ancestor_and_workspace_replacement_fail_closed(self):
        link = self.base / "link"
        link.symlink_to(self.store.root, target_is_directory=True)
        with self.assertRaises(WorkspaceFenceError):
            WorkspaceFenceStore(link / "another")
        self.assertFalse((self.store.root / "another").exists())
        self.store.issue(self.token, self.workspace)
        self.project.rename(self.base / "old-project")
        self.project.mkdir()
        (self.project / "note.txt").write_text("replacement directory\n")
        with self.assertRaises(WorkspaceFenceError):
            self.store.revoke(self.token, self.workspace)
        self.assertEqual(json.loads(self.path.read_text())["payload"]["status"], "active")

    def test_fence_store_must_stay_outside_writable_workspace(self):
        inside = WorkspaceFenceStore(self.project / "private-fences")
        with self.assertRaises(WorkspaceFenceError):
            inside.new_token(
                self.workspace, effect_id=str(uuid4()), action_digest=self.token.action_digest,
                arguments_digest=self.arguments_digest, owner_id=self.token.owner_id, epoch=1,
            )

    def test_noncanonical_and_corrupt_state_encodings_fail_closed(self):
        self.store.issue(self.token, self.workspace)
        original = self.path.read_bytes()
        data = json.loads(original)
        extra = json.loads(original)
        extra["payload"]["extra"] = "unexpected"
        variants = (
            json.dumps(data).encode(),
            b'{"payload":{},"payload":{},"payload_digest":"x"}\n',
            b'{"payload":NaN,"payload_digest":"x"}\n',
            original.replace(b'"active"', b'"revoked"'),
            json.dumps(extra).encode(),
        )
        for raw in variants:
            with self.subTest(raw=raw[:45]):
                self.path.write_bytes(raw)
                with self.assertRaises(WorkspaceFenceError):
                    self.check()
                with self.assertRaises(WorkspaceFenceError):
                    self.store.revoke(self.token, self.workspace)
        self.path.write_bytes(original)
        self.check()

    def test_descriptor_shape_types_and_binding_are_strict(self):
        original = self.token.to_dict()
        variants = [
            {**original, "unexpected": True}, {**original, "version": True},
            {**original, "epoch": 0}, {**original, "epoch": True},
            {**original, "root_inode": self.token.root_inode + 1},
            {**original, "owner_id": "not-an-owner"}, {**original, "root": "../fences"},
        ]
        for value in variants:
            with self.subTest(value=value):
                if value["root_inode"] != self.token.root_inode:
                    changed = WorkspaceFenceToken.from_dict(value)
                    with self.assertRaises(WorkspaceFenceError):
                        WorkspaceFenceStore.from_token(changed)
                else:
                    with self.assertRaises((ValueError, TypeError)):
                        WorkspaceFenceToken.from_dict(value)
        another = replace(self.token, workspace_digest="b" * 64)
        with self.assertRaises(WorkspaceFenceError):
            self.store.issue(another, self.workspace)

    def test_fsync_failure_after_revoke_rename_does_not_claim_success_and_retry_syncs(self):
        self.store.issue(self.token, self.workspace)
        real_fsync = os.fsync
        failed = False

        def fail_directory(descriptor):
            nonlocal failed
            if stat.S_ISDIR(os.fstat(descriptor).st_mode) and not failed:
                failed = True
                raise OSError("injected directory sync failure")
            return real_fsync(descriptor)

        with patch("aetheros.workspaces.fencing.os.fsync", side_effect=fail_directory):
            with self.assertRaises(WorkspaceFenceError):
                self.store.revoke(self.token, self.workspace)
        self.assertTrue(failed)
        self.assertEqual(json.loads(self.path.read_text())["payload"]["status"], "revoked")
        self.assertEqual(self.path.stat().st_nlink, 1)
        with self.assertRaises(WorkspaceFenceError):
            self.store.issue(self.token, self.workspace)
        digest = self.store.revoke(self.token, self.workspace)
        self.assertEqual(digest, hashlib.sha256(self.path.read_bytes()).hexdigest())
        with self.assertRaises(WorkspaceFenceError):
            self.check()

    def test_failed_revoke_before_publication_leaves_active_gate_and_does_not_acknowledge(self):
        self.store.issue(self.token, self.workspace)
        original = self.path.read_bytes()
        with patch("aetheros.workspaces.fencing.os.rename", side_effect=OSError("injected")):
            with self.assertRaises(WorkspaceFenceError):
                self.store.revoke(self.token, self.workspace)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.store.root.glob(".fence-*.tmp")), [])
        self.check()
        self.store.revoke(self.token, self.workspace)
        with self.assertRaises(WorkspaceFenceError):
            self.check()


if __name__ == "__main__":
    unittest.main()
