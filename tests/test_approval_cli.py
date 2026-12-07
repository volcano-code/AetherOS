"""Explicit credential handoff without logs, overwrite or symlink traversal."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest

from aetheros.approvals import ApprovalError
from aetheros.approvals.cli import main, open_credentials, write_private_token
from aetheros.delivery.artifacts import DeliveryArtifactError


class ApprovalCLITests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def test_issue_private_handoff_and_revoke_roundtrip(self):
        data = self.root / "private"
        token_file = data / "alice.token"
        output = io.StringIO()
        with redirect_stdout(output):
            status = main(["issue", "--data-dir", str(data), "--owner", "alice",
                           "--token-file", str(token_file)])
        self.assertEqual(status, 0)
        token = token_file.read_text().strip()
        self.assertFalse(token in output.getvalue(), "credential leaked to stdout")
        self.assertEqual(token_file.stat().st_mode & 0o777, 0o600)
        self.assertEqual((data / "ledger.sqlite").stat().st_mode & 0o777, 0o600)
        store, credentials = open_credentials(data)
        try:
            self.assertEqual(credentials.authenticate(token).owner_id, "alice")
            identifier = json.loads(output.getvalue())["credential_id"]
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(["revoke", "--data-dir", str(data),
                                       "--credential-id", identifier]), 0)
            with self.assertRaises(ApprovalError):
                credentials.authenticate(token)
        finally:
            store.close()

    def test_failed_token_handoff_keeps_existing_file_and_revokes_new_grant(self):
        data = self.root / "private"
        data.mkdir(mode=0o700)
        target = data / "alice.token"
        target.write_text("original")
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            self.assertEqual(main(["issue", "--data-dir", str(data), "--owner", "alice",
                                   "--token-file", str(target)]), 2)
        self.assertEqual(target.read_text(), "original")
        self.assertEqual(output.getvalue(), "")
        self.assertEqual(json.loads(errors.getvalue())["code"], "token_file_already_exists")
        store, credentials = open_credentials(data)
        try:
            record = next(credentials.artifacts.root.glob("*.json"))
            events = store.verify_stream(credentials.stream_id(record.stem))
            self.assertEqual(events[-1].event_type, "approval.credential_revoked")
        finally:
            store.close()

    def test_public_directory_and_symlink_token_destination_are_rejected(self):
        public = self.root / "public"
        public.mkdir(mode=0o755)
        with self.assertRaises(ApprovalError):
            write_private_token(public / "token", "test-value")
        private = self.root / "private"
        private.mkdir(mode=0o700)
        target = private / "target"
        target.write_text("unchanged")
        link = private / "link"
        link.symlink_to(target)
        with self.assertRaises(ApprovalError):
            write_private_token(link, "test-value")
        self.assertEqual(target.read_text(), "unchanged")
        parent_link = self.root / "alias"
        parent_link.symlink_to(private, target_is_directory=True)
        with self.assertRaises(OSError):
            write_private_token(parent_link / "new-token", "test-value")

    def test_existing_public_or_linked_database_is_not_opened(self):
        for case in ("mode", "symlink", "hardlink"):
            with self.subTest(case=case):
                root = self.root / case
                root.mkdir(mode=0o700)
                target = self.root / (case + ".sqlite")
                target.touch(mode=0o600)
                database = root / "ledger.sqlite"
                if case == "mode":
                    database.touch(mode=0o644)
                elif case == "symlink":
                    database.symlink_to(target)
                else:
                    os.link(target, database)
                with self.assertRaises((ApprovalError, DeliveryArtifactError, OSError)):
                    open_credentials(root)


if __name__ == "__main__":
    unittest.main()
