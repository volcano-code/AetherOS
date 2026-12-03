"""Filesystem integrity and crash/concurrency contracts for private reviews."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.effects.gateway import DispatchScope, PreparedDispatch, ToolIdentity, content_digest
from aetheros.ledger.models import canonical_json
from aetheros.tasks.workspace import WorkspaceTaskProposal
from aetheros.tasks.workspace_review_store import (
    LIMIT,
    WorkspaceReviewArtifactError,
    WorkspaceReviewStore,
)
from aetheros.workspaces.files import (
    WORKSPACE_SCHEMA,
    WORKSPACE_TOOL_NAME,
    ScopedWorkspace,
    WorkspaceSpec,
)


@unittest.skipUnless(os.name == "posix", "review artifacts require POSIX")
class WorkspaceReviewStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.workspace_root = self.base / "workspace"
        self.workspace_root.mkdir()
        (self.workspace_root / "note.txt").write_text("before\n")
        self.workspace = WorkspaceSpec(self.workspace_root, ("note.txt",), "store-test")
        self.proposal = self.proposal_for("after\n")
        self.store = WorkspaceReviewStore(self.base / "reviews")
        self.path = self.store.root / (self.proposal.action.effect_id + ".json")

    def proposal_for(self, replacement, *, effect_id=None):
        preview = ScopedWorkspace(self.workspace).preview("note.txt", replacement)
        scope = DispatchScope(
            "host", "owner", "task-store", "execution-store", "registry-worker:store",
            "workspace:store-test", "a" * 64, "hermes.registry.workspace",
        )
        action = PreparedDispatch(
            effect_id or str(uuid4()), scope,
            ToolIdentity(WORKSPACE_TOOL_NAME, content_digest(WORKSPACE_SCHEMA), self.workspace.manifest.digest),
            {"workspace_digest": self.workspace.digest, "edit": preview.edit.to_dict()},
            datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        return WorkspaceTaskProposal(action, preview)

    def save(self):
        return self.store.save(self.proposal, workspace=self.workspace)

    def rewrite(self, change):
        envelope = json.loads(self.path.read_text())
        change(envelope["payload"])
        envelope["payload_digest"] = content_digest(envelope["payload"])
        self.path.write_text(canonical_json(envelope) + "\n")

    def test_round_trip_binds_workspace_descriptor_and_exact_bytes(self):
        digest = self.save()
        record = self.store.load_record(self.proposal.action.effect_id, expected_digest=digest)
        self.assertEqual(record.proposal, self.proposal)
        self.assertEqual(record.workspace, self.workspace)
        self.assertEqual(record.digest, hashlib.sha256(self.path.read_bytes()).hexdigest())
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.store.root.stat().st_mode), 0o700)

    def test_restored_workspace_does_not_repin_replaced_directory(self):
        self.save()
        self.workspace_root.rename(self.base / "old-workspace")
        self.workspace_root.mkdir()
        record = self.store.load_record(self.proposal.action.effect_id)
        self.assertEqual(record.workspace.root_inode, self.workspace.root_inode)
        self.assertNotEqual(record.workspace.root_inode, self.workspace_root.stat().st_ino)

    def test_expected_digest_and_proposal_are_verified_from_one_read(self):
        digest = self.save()
        with patch.object(self.store, "_read_bytes", wraps=self.store._read_bytes) as reader:
            record = self.store.load_record(self.proposal.action.effect_id, expected_digest=digest)
        self.assertEqual(reader.call_count, 1)
        self.assertEqual(record.proposal, self.proposal)
        with self.assertRaises(WorkspaceReviewArtifactError):
            self.store.load_record(self.proposal.action.effect_id, expected_digest="0" * 64)

    def test_existing_public_root_is_rejected_without_chmod(self):
        root = self.base / "public-reviews"
        root.mkdir(mode=0o755)
        root.chmod(0o755)
        with self.assertRaises(WorkspaceReviewArtifactError):
            WorkspaceReviewStore(root)
        self.assertEqual(stat.S_IMODE(root.stat().st_mode), 0o755)

    def test_symlink_ancestor_is_rejected_before_creating_a_child(self):
        target = self.base / "target"
        target.mkdir()
        alias = self.base / "alias"
        alias.symlink_to(target, target_is_directory=True)
        with self.assertRaises(WorkspaceReviewArtifactError):
            WorkspaceReviewStore(alias / "new-reviews")
        self.assertFalse((target / "new-reviews").exists())

    def test_replaced_or_symlinked_root_is_rejected(self):
        self.save()
        self.store.root.rename(self.base / "old-reviews")
        self.store.root.mkdir(mode=0o700)
        with self.assertRaises(WorkspaceReviewArtifactError):
            self.store.load(self.proposal.action.effect_id)
        self.store.root.rmdir()
        self.store.root.symlink_to(self.base / "old-reviews", target_is_directory=True)
        with self.assertRaises(WorkspaceReviewArtifactError):
            self.store.load(self.proposal.action.effect_id)

    def test_permission_drift_on_file_and_root_fails_closed(self):
        self.save()
        self.path.chmod(0o644)
        with self.assertRaises(WorkspaceReviewArtifactError):
            self.store.load(self.proposal.action.effect_id)
        self.path.chmod(0o600)
        self.store.root.chmod(0o750)
        with self.assertRaises(WorkspaceReviewArtifactError):
            self.store.load(self.proposal.action.effect_id)
        self.store.root.chmod(0o700)

    def test_special_permission_bits_fail_closed(self):
        self.save()
        self.path.chmod(0o4600)
        with self.assertRaises(WorkspaceReviewArtifactError):
            self.store.load(self.proposal.action.effect_id)

    def test_hard_link_and_symlink_artifacts_fail_closed(self):
        self.save()
        alias = self.base / "hard-link"
        os.link(self.path, alias)
        with self.assertRaises(WorkspaceReviewArtifactError):
            self.store.load(self.proposal.action.effect_id)
        self.path.unlink()
        self.path.symlink_to(alias)
        with self.assertRaises(WorkspaceReviewArtifactError):
            self.store.load(self.proposal.action.effect_id)

    def test_fifo_is_rejected_without_waiting_for_a_writer(self):
        os.mkfifo(self.path, 0o600)
        with self.assertRaises(WorkspaceReviewArtifactError):
            self.store.load(self.proposal.action.effect_id)

    def test_concurrent_same_effect_saves_are_idempotent(self):
        def save(_):
            return WorkspaceReviewStore(self.store.root).save(self.proposal, workspace=self.workspace)

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(save, range(18)))
        self.assertEqual(len(set(results)), 1)
        self.assertEqual(self.path.stat().st_nlink, 1)
        self.assertEqual(list(self.store.root.iterdir()), [self.path])
        self.assertEqual(self.store.load_record(self.proposal.action.effect_id).proposal, self.proposal)

    def test_concurrent_conflicting_saves_never_replace_the_winner(self):
        other = self.proposal_for("different\n", effect_id=self.proposal.action.effect_id)

        def save(proposal):
            try:
                return WorkspaceReviewStore(self.store.root).save(proposal, workspace=self.workspace)
            except WorkspaceReviewArtifactError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(save, [self.proposal, other]))
        self.assertEqual(sum(result is not None for result in results), 1)
        record = self.store.load_record(self.proposal.action.effect_id)
        self.assertIn(record.proposal, [self.proposal, other])
        self.assertEqual(record.digest, next(result for result in results if result is not None))

    def test_crash_window_after_publish_has_no_hard_link_trap(self):
        real_fsync = os.fsync
        calls = []

        def fail_directory_sync(descriptor):
            calls.append(descriptor)
            if stat.S_ISDIR(os.fstat(descriptor).st_mode):
                raise OSError("simulated failure after rename")
            return real_fsync(descriptor)

        with patch("aetheros.tasks.workspace_review_store.os.fsync", side_effect=fail_directory_sync):
            with self.assertRaises(WorkspaceReviewArtifactError):
                self.save()
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.path.stat().st_nlink, 1)
        restarted = WorkspaceReviewStore(self.store.root)
        digest = restarted.save(self.proposal, workspace=self.workspace)
        self.assertEqual(restarted.load_record(self.proposal.action.effect_id, expected_digest=digest).proposal,
                         self.proposal)
        self.assertEqual(list(self.store.root.iterdir()), [self.path])

    def test_failed_write_does_not_publish_or_remove_another_writer_temp(self):
        unrelated = self.store.root / ".review-other-writer.tmp"
        unrelated.write_text("leave me alone")
        with patch("aetheros.tasks.workspace_review_store.os.write", side_effect=OSError("disk full")):
            with self.assertRaises(WorkspaceReviewArtifactError):
                self.save()
        self.assertFalse(self.path.exists())
        self.assertEqual(unrelated.read_text(), "leave me alone")
        self.assertEqual(list(self.store.root.iterdir()), [unrelated])
        self.save()

    def test_process_exit_before_and_after_publish_does_not_block_next_save(self):
        for phase in ("before-publish", "after-publish"):
            with self.subTest(phase=phase):
                root = self.base / phase
                store = WorkspaceReviewStore(root)

                def crash():
                    real_fsync = os.fsync

                    def exit_at_sync(descriptor):
                        real_fsync(descriptor)
                        is_directory = stat.S_ISDIR(os.fstat(descriptor).st_mode)
                        if is_directory == (phase == "after-publish"):
                            # The OS, rather than finally blocks, must release
                            # the lock/fds. Before rename an inert temp remains.
                            os._exit(77)

                    with patch("aetheros.tasks.workspace_review_store.os.fsync", side_effect=exit_at_sync):
                        WorkspaceReviewStore(root).save(self.proposal, workspace=self.workspace)

                process = multiprocessing.get_context("fork").Process(target=crash)
                process.start()
                process.join(timeout=5)
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=5)
                    self.fail("artifact writer did not exit at the injected crash boundary")
                self.assertEqual(process.exitcode, 77)
                path = root / self.path.name
                self.assertEqual(path.exists(), phase == "after-publish")
                digest = store.save(self.proposal, workspace=self.workspace)
                self.assertEqual(store.load_record(self.proposal.action.effect_id, expected_digest=digest).proposal,
                                 self.proposal)
                self.assertEqual(path.stat().st_nlink, 1)

    def test_duplicate_keys_and_nonfinite_values_fail_closed(self):
        self.save()
        raw = self.path.read_text()
        for forged in [raw.replace('"version":2', '"version":2,"version":2', 1),
                       raw.replace('"version":2', '"version":NaN', 1)]:
            self.path.write_text(forged)
            with self.assertRaises(WorkspaceReviewArtifactError):
                self.store.load(self.proposal.action.effect_id)

    def test_closed_payload_and_preview_schema_even_with_recomputed_hash(self):
        self.save()
        original = self.path.read_bytes()
        for change in [lambda p: p.update({"unknown": True}),
                       lambda p: p["preview"].update({"unknown": True}),
                       lambda p: p.update({"version": True})]:
            self.path.write_bytes(original)
            self.rewrite(change)
            with self.assertRaises(WorkspaceReviewArtifactError):
                self.store.load(self.proposal.action.effect_id)

    def test_edit_and_workspace_cannot_diverge_from_action(self):
        self.save()
        original = self.path.read_bytes()

        def change_edit(payload):
            payload["preview"]["edit"]["replacement"] = "forged\n"
            payload["preview"]["after_digest"] = hashlib.sha256(b"forged\n").hexdigest()

        for change in [change_edit, lambda p: p["workspace"].update({"root_inode": 1})]:
            self.path.write_bytes(original)
            self.rewrite(change)
            with self.assertRaises(WorkspaceReviewArtifactError):
                self.store.load(self.proposal.action.effect_id)

    def test_oversized_artifact_fails_closed(self):
        self.save()
        self.path.write_bytes(b"x" * (LIMIT + 1))
        with self.assertRaises(WorkspaceReviewArtifactError):
            self.store.load(self.proposal.action.effect_id)

    def test_legacy_v1_artifact_is_inspectable_but_has_no_workspace_authority(self):
        self.save()

        def legacy(payload):
            payload["version"] = 1
            del payload["workspace"]

        self.rewrite(legacy)
        record = self.store.load_record(self.proposal.action.effect_id)
        self.assertEqual(record.proposal, self.proposal)
        self.assertIsNone(record.workspace)

    def test_invalid_preview_cannot_be_saved(self):
        forged = replace(self.proposal, preview=replace(self.proposal.preview, after_digest="0" * 64))
        with self.assertRaises(WorkspaceReviewArtifactError):
            self.store.save(forged, workspace=self.workspace)
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()
