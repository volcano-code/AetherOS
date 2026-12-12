"""Split write scope from developer-test inputs without upgrading existing approvals."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from aetheros.capabilities import CapabilityRegistry
from aetheros.effects.gateway import DispatchDenied
from aetheros.harness import HarnessSpec
from aetheros.ledger import SQLiteEventStore
from aetheros.security.approval import ApprovalRequest, decide
from aetheros.tasks import TaskOrchestrator
from aetheros.tasks.model_proposal import ProposalContext
from aetheros.tasks.workspace import WorkspaceTaskService
from aetheros.tasks.workspace_review_store import WorkspaceReviewStore
from aetheros.testing.snapshot import SnapshotError, SnapshotStore
from aetheros.workspaces import ScopedWorkspace, WorkspaceEdit, WorkspaceRejected, WorkspaceSpec
from scripts.aetheros_model_probe import context_for


TARGET = "solution.py"
TEST = "tests/test_contract.py"


class SplitWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.base / "source"
        (self.root / "tests").mkdir(parents=True)
        (self.root / TARGET).write_text("pass\n")
        (self.root / TEST).write_text("assert False\n")
        self.snapshots = SnapshotStore(self.base / "snapshots")

    def split(self, read_only=(TEST,)):
        return WorkspaceSpec(self.root, (TARGET,), "repo", read_only_paths=read_only)

    def test_existing_descriptor_and_manifest_are_unchanged(self):
        old = WorkspaceSpec(self.root, (TARGET, TEST), "repo")
        info = self.root.stat()
        descriptor = {
            "version": 1, "root": str(self.root), "workspace_id": "repo",
            "allowed_paths": [TARGET, TEST], "root_device": info.st_dev, "root_inode": info.st_ino,
        }
        self.assertEqual(old.to_dict(), descriptor)
        self.assertEqual(WorkspaceSpec.from_dict(descriptor), old)
        self.assertEqual(old.manifest.version, "1")
        self.assertEqual(old.manifest.filesystem_read, old.manifest.filesystem_write)
        self.assertEqual(ScopedWorkspace(old).preview(TEST, "pass").edit.path, TEST)

    def test_round_trip_limits_edit_to_target_even_with_valid_test_digest(self):
        spec = self.split()
        descriptor = json.loads(json.dumps(spec.to_dict()))
        restored = WorkspaceSpec.from_dict(descriptor)
        self.assertEqual(restored, spec)
        self.assertEqual(restored.manifest.version, "2")
        self.assertEqual(restored.manifest.filesystem_read, tuple(
            str(self.root / path) for path in (TARGET, TEST)
        ))
        self.assertEqual(restored.manifest.filesystem_write, (str(self.root / TARGET),))
        workspace = ScopedWorkspace(restored)
        with self.assertRaisesRegex(WorkspaceRejected, "path_not_allowed"):
            workspace.preview(TEST, "pass")
        edit = WorkspaceEdit(TEST, hashlib.sha256(b"assert False\n").hexdigest(), "pass")
        result = workspace.apply({"workspace_digest": spec.digest, "edit": edit.to_dict()})
        self.assertEqual(result["code"], "path_not_allowed")
        self.assertEqual((self.root / TEST).read_bytes(), b"assert False\n")
        valid = workspace.preview(TARGET, "answer = 42\n")
        result = workspace.apply({"workspace_digest": spec.digest, "edit": valid.edit.to_dict()})
        self.assertEqual(result["status"], "applied")
        self.assertEqual((self.root / TARGET).read_bytes(), b"answer = 42\n")

    def test_snapshot_includes_only_the_two_scopes_and_rejects_changed_developer_test(self):
        spec = self.split()
        (self.root / "private.py").write_text("SECRET")
        revision = self.snapshots.revision_for(spec)
        snap = self.snapshots.capture(spec, run_id=str(uuid4()), expected_revision=revision)
        self.assertEqual([f.path for f in snap.files], [TARGET, TEST])
        self.assertFalse((snap.root / "private.py").exists())
        (self.root / TEST).write_text("pass\n")
        with self.assertRaises(SnapshotError):
            self.snapshots.capture(spec, run_id=str(uuid4()), expected_revision=revision)
        self.assertEqual((self.snapshots.validate(snap).root / TEST).read_bytes(), b"assert False\n")
        (self.root / TEST).unlink()
        (self.root / TEST).symlink_to(self.root / "private.py")
        with self.assertRaises(SnapshotError):
            self.snapshots.capture(spec, run_id=str(uuid4()))

    def test_scope_changes_invalidate_old_action_and_capability(self):
        legacy = WorkspaceSpec(self.root, (TARGET, TEST), "repo")
        split = self.split()
        args = {
            "workspace_digest": legacy.digest,
            "edit": ScopedWorkspace(legacy).preview(TEST, "pass").edit.to_dict(),
        }
        self.assertEqual(ScopedWorkspace(split).apply(args)["code"], "workspace_mismatch")
        self.assertNotEqual(split.manifest.digest, legacy.manifest.digest)
        self.assertNotEqual(split.digest, self.split(("other.py",)).digest)
        self.assertNotEqual(split.manifest.digest, self.split(("other.py",)).manifest.digest)

    def test_invalid_read_only_scopes_are_rejected_before_use(self):
        for paths in (
            (TARGET,), (TARGET.upper(),), (TARGET + "/bad",), ("../test",), ("tests", TEST),
            (TEST, TEST), (None,), TEST, None, [f"test{n}.py" for n in range(128)],
        ):
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                self.split(paths)

    def test_reject_noncanonical_or_downgraded_descriptor(self):
        valid = self.split().to_dict()
        for descriptor in (
            {**valid, "version": 1},
            {**valid, "version": True},
            {**valid, "read_only_paths": []},
            {**valid, "read_only_paths": [TARGET]},
            {**valid, "read_only_paths": ["../test"]},
            {k: v for k, v in valid.items() if k != "read_only_paths"},
        ):
            with self.subTest(descriptor=descriptor), self.assertRaises(ValueError):
                WorkspaceSpec.from_dict(descriptor)

    def test_neither_old_capability_nor_a_model_candidate_can_edit_tests(self):
        class Client:
            session_id = "fixture"
            workspace = self.split()

        store = self.enterContext(SQLiteEventStore(self.base / "db"))
        tasks = TaskOrchestrator(store)
        harness = HarnessSpec("development", "Propose one change")
        task = tasks.create_task(user_id="owner", goal="repair", harness=harness)
        receipt = context_for(task.task_id)
        context = ProposalContext(receipt.issue, receipt.revision, TEST, "assert False\n", task.task_id)
        edit = WorkspaceEdit(TEST, context.source_sha256, "pass")
        expires = datetime.now(timezone.utc) + timedelta(minutes=1)
        for workspace, expected in (
            (WorkspaceSpec(self.root, (TARGET, TEST), "repo"), DispatchDenied),
            (Client.workspace, WorkspaceRejected),
        ):
            registry = CapabilityRegistry()
            manifest = workspace.manifest
            digest = "sha256:" + manifest.digest
            approval = decide(
                ApprovalRequest("review", "owner", digest),
                actor_id="owner", action_digest=digest, approve=True,
            )
            registry.review(manifest, approval=approval)
            registry.pin(Client.session_id, manifest)
            service = WorkspaceTaskService(
                tasks, Client(), registry, review_store=WorkspaceReviewStore(self.base / "reviews"),
            )
            with self.subTest(manifest=manifest.version), self.assertRaises(expected):
                service.prepare_candidate(context, edit, harness=harness, expires_at=expires)
            self.assertEqual(len(store.verify_stream(tasks.stream_id(task.task_id))), 1)
        self.assertEqual((self.root / TEST).read_text(), "assert False\n")
