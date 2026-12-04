"""Write-boundary fencing, including real processes paused around replacement."""

from contextlib import contextmanager
import multiprocessing
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.effects.gateway import content_digest
from aetheros.workspaces.files import ScopedWorkspace, WorkspaceSpec
from aetheros.workspaces.fencing import (
    WorkspaceFenceBusy,
    WorkspaceFenceError,
    WorkspaceFenceStore,
    WorkspaceFenceToken,
)


def _paused_writer(connection, workspace_data, token_data, arguments, pause):
    """A real file backend process; no fake registry or owner lease is implied."""
    try:
        workspace = ScopedWorkspace(WorkspaceSpec.from_dict(workspace_data))
        token = WorkspaceFenceToken.from_dict(token_data)
        if pause == "before_apply":
            connection.send("ready")
            if not connection.poll(5) or connection.recv() != "continue":
                raise RuntimeError("parent did not release the delayed writer")
            result = workspace.apply(arguments, fence=token)
        else:
            original_replace = os.replace

            def pause_before_replace(*args, **kwargs):
                connection.send("before_replace")
                if not connection.poll(5) or connection.recv() != "continue":
                    raise RuntimeError("parent did not release the locked writer")
                return original_replace(*args, **kwargs)

            with patch("aetheros.workspaces.files.os.replace", side_effect=pause_before_replace):
                result = workspace.apply(arguments, fence=token)
        connection.send(result)
    except BaseException as exc:
        connection.send({"child_error": type(exc).__name__})
    finally:
        connection.close()


class WorkspaceFencedFileTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.project = self.root / "project"
        self.project.mkdir()
        self.target = self.project / "note.txt"
        self.target.write_text("before\n")
        self.spec = WorkspaceSpec(self.project, ("note.txt",), "fenced-file-tests")
        self.workspace = ScopedWorkspace(self.spec)
        preview = self.workspace.preview("note.txt", "after\n")
        self.arguments = {"workspace_digest": self.spec.digest, "edit": preview.edit.to_dict()}
        self.fences = WorkspaceFenceStore(self.root / "private-fences")
        self.token = self.new_token()
        self.fences.issue(self.token, self.spec)

    def tearDown(self):
        self.temporary.cleanup()

    def new_token(self):
        return self.fences.new_token(
            self.spec, effect_id=str(uuid4()), action_digest="sha256:" + "a" * 64,
            arguments_digest=content_digest(self.arguments), owner_id=str(uuid4()), epoch=1,
        )

    @contextmanager
    def child(self, pause):
        context = multiprocessing.get_context("fork")
        parent_connection, child_connection = context.Pipe()
        process = context.Process(
            target=_paused_writer,
            args=(child_connection, self.spec.to_dict(), self.token.to_dict(), self.arguments, pause),
        )
        process.start()
        child_connection.close()
        try:
            yield process, parent_connection
        finally:
            parent_connection.close()
            process.join(timeout=3)
            if process.is_alive():
                process.terminate()
                process.join(timeout=3)
            process.close()

    def receive(self, connection):
        self.assertTrue(connection.poll(5), "child process did not reach the expected boundary")
        return connection.recv()

    def assert_fenced(self, result):
        self.assertEqual(result, {
            "status": "rejected", "code": "worker_fenced", "workspace_digest": self.spec.digest,
        })
        self.assertEqual(self.target.read_text(), "before\n")
        self.assertEqual(list(self.project.glob(".aetheros-*.tmp")), [])

    def test_missing_revoked_and_invalid_tokens_fail_closed_before_writing(self):
        missing = self.new_token()
        self.assert_fenced(self.workspace.apply(self.arguments, fence=missing))
        self.assert_fenced(self.workspace.apply(self.arguments, fence=object()))
        self.fences.revoke(self.token, self.spec)
        self.assert_fenced(self.workspace.apply(self.arguments, fence=self.token))

    def test_fence_cannot_be_reused_for_different_edit_arguments(self):
        changed = {
            "workspace_digest": self.spec.digest,
            "edit": dict(self.arguments["edit"], replacement="another change\n"),
        }
        self.assert_fenced(self.workspace.apply(changed, fence=self.token))

    def test_real_delayed_process_cannot_write_after_confirmed_revocation(self):
        with self.child("before_apply") as (process, connection):
            self.assertEqual(self.receive(connection), "ready")
            digest = self.fences.revoke(self.token, self.spec)
            self.assertEqual(len(digest), 64)
            connection.send("continue")
            self.assert_fenced(self.receive(connection))
            process.join(timeout=3)
            self.assertEqual(process.exitcode, 0)
        with self.assertRaises(WorkspaceFenceError):
            self.fences.issue(self.token, self.spec)

    def test_revocation_cannot_claim_success_while_real_writer_holds_rename_lock(self):
        with self.child("before_rename") as (process, connection):
            self.assertEqual(self.receive(connection), "before_replace")
            with self.assertRaises(WorkspaceFenceBusy):
                self.fences.revoke(self.token, self.spec)
            self.assertEqual(self.target.read_text(), "before\n")
            connection.send("continue")
            self.assertEqual(self.receive(connection)["status"], "applied")
            process.join(timeout=3)
            self.assertEqual(process.exitcode, 0)
        self.assertEqual(self.target.read_text(), "after\n")
        self.assertEqual(len(self.fences.revoke(self.token, self.spec)), 64)
        with self.assertRaises(WorkspaceFenceError):
            self.fences.issue(self.token, self.spec)

    def test_fence_is_checked_again_immediately_before_replace(self):
        original = WorkspaceFenceStore.assert_live
        calls = []

        def lose_gate_before_replace(store, token, workspace, **kwargs):
            calls.append(token.digest)
            if len(calls) == 2:
                raise WorkspaceFenceError("simulated missing gate at the write boundary")
            return original(store, token, workspace, **kwargs)

        with patch.object(WorkspaceFenceStore, "assert_live", autospec=True,
                          side_effect=lose_gate_before_replace):
            self.assert_fenced(self.workspace.apply(self.arguments, fence=self.token))
        self.assertEqual(len(calls), 2)

    def test_failure_after_fenced_rename_is_still_uncertain(self):
        original_fsync = os.fsync

        def fail_directory_sync(descriptor):
            if stat.S_ISDIR(os.fstat(descriptor).st_mode):
                raise OSError("directory sync failed after rename")
            return original_fsync(descriptor)

        with patch("aetheros.workspaces.files.os.fsync", side_effect=fail_directory_sync):
            with self.assertRaises(OSError):
                self.workspace.apply(self.arguments, fence=self.token)
        self.assertEqual(self.target.read_text(), "after\n")


if __name__ == "__main__":
    unittest.main()
