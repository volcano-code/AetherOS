"""The operator configures a single offline profile. No server issues a token."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from aetheros.approvals import ApprovalError
from aetheros.approvals.cli import open_credentials
from scripts import aetheros_workbench as cli


class HostCommands(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state = self.folder / "state"
        self.secret = self.folder / "credential"
        self.enterContext(patch.object(cli, "verify_hermes_checkout"))
        self.args = ["--data-dir", str(self.state), "--image-id", "sha256:" + "a" * 64,
                     "--test-image-id", "sha256:" + "b" * 64, "--hermes-python", sys.executable]

    def invoke(self, *args, expected=0):
        log = StringIO()
        with redirect_stdout(log), redirect_stderr(log):
            self.assertEqual(cli.main(list(args)), expected)
        return log.getvalue()

    def test_new_profile_only_once_and_secrets_never_printed(self):
        result = self.invoke("init", *self.args, "--token-file", str(self.secret))
        token = self.secret.read_text().strip()
        self.assertNotIn(token, result)
        self.assertEqual(self.secret.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o700)
        self.assertEqual(json.loads(result)["owner"], "demo:operator")
        self.invoke("init", *self.args, "--token-file", str(self.secret), expected=1)
        self.assertEqual(self.secret.read_text().strip(), token)

    def test_project_snapshots_forwarded_to_supervisor(self):
        specs = ["/repo with space", "/another::" + "a"*40]
        with patch.object(cli, "supervise") as session:
            self.invoke("demo", *self.args, "--repository", specs[0], "--repository", specs[1])
        self.assertEqual(session.call_args.args[3:], (None, specs))

    def test_feedback_directory_is_forwarded_only_when_explicitly_requested(self):
        root = self.folder / "offline repos"
        with patch.object(cli, "supervise") as session:
            self.invoke("demo", *self.args, "--feedback-repos", str(root))
        session.assert_called_once()
        self.assertEqual(session.call_args.kwargs, {"feedback_repos": root})
        self.assertEqual(session.call_args.args[:2], (self.state, 8765))

    def test_demo_reopens_same_profile_and_revokes_its_credential_on_exit(self):
        observed = []

        def session(root, port, secret):
            self.assertEqual((root, port), (self.state, 8765))
            token = secret.read_text().strip()
            store, credentials = open_credentials(root)
            with store:
                self.assertEqual(credentials.authenticate(token).owner_id, "demo:operator")
            observed.append((token, secret))

        with patch.object(cli, "supervise", side_effect=session), patch("socket.socket"):
            for _ in range(2):
                log = self.invoke("demo", *self.args)
                token, secret = observed[-1]
                self.assertNotIn(token, log)
                self.assertFalse(secret.exists())
                store, credentials = open_credentials(self.state)
                with store, self.assertRaises(ApprovalError):
                    credentials.authenticate(token)
            self.invoke("demo", *self.args, "--image-id", "sha256:" + "f" * 64, expected=1)
        self.assertEqual(len(observed), 2)
        self.assertNotEqual(observed[0][0], observed[1][0])

    def test_local_model_is_explicit_and_cannot_change_on_resume(self):
        with patch.object(cli, "supervise") as start, patch.object(
                cli.socket, "socket", autospec=True):
            self.invoke("demo", *self.args, "--local-qwen")
            self.invoke("demo", *self.args, expected=1)
            self.assertEqual(start.call_count, 1)
            self.invoke("demo", *self.args, "--local-qwen")
            self.assertEqual(start.call_count, 2)

    def test_no_implicit_profile_creation_or_external_bind(self):
        for command in ("worker", "serve"):
            self.invoke(command, "--data-dir", str(self.state), expected=1)
        self.assertFalse(self.state.exists())
        with self.assertRaises(SystemExit):
            self.invoke("serve", "--data-dir", str(self.state), "--host", "0.0.0.0")

    def test_agent_profile_cannot_change_to_single_completion_or_fixture(self):
        with patch.object(cli, "supervise") as start, patch.object(
                cli.socket, "socket", autospec=True):
            self.invoke("demo", *self.args, "--agent")
            self.invoke("demo", *self.args, "--local-qwen", expected=1)
            self.invoke("demo", *self.args, expected=1)
            self.invoke("demo", *self.args, "--agent")
            self.assertEqual(start.call_count, 2)
