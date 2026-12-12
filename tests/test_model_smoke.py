"""No provider credentials or network. Verify the separate local opt-in boundary."""

from argparse import Namespace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import aetheros_live_model_smoke as smoke


class SmokeTests(unittest.TestCase):
    def test_missing_opt_in_or_ci_does_not_open_transport_or_ledger(self):
        with tempfile.TemporaryDirectory() as root:
            args = dict(
                allow_one_paid_request=True, authorized_commit="a" * 40,
                ledger=Path(root) / "attempt.sqlite", image_id="sha256:" + "b" * 64,
                max_estimated_micro_usd=5000,
            )
            for changes, env, dirty in (
                ({"allow_one_paid_request": False}, {}, False),
                ({"authorized_commit": "c" * 40}, {}, False),
                ({"max_estimated_micro_usd": None}, {}, False),
                ({}, {"GITHUB_ACTIONS": "true"}, False),
                ({}, {"CI": "true"}, False),
                ({}, {smoke.KEY_NAME: ""}, False),
                ({}, {}, True),
            ):
                with (
                    self.subTest(changes=changes, env=env, dirty=dirty),
                    patch.object(smoke.os, "environ", {smoke.KEY_NAME: "fixture", **env}),
                    patch.object(smoke.subprocess, "check_output",
                                 side_effect=["a" * 40, b" M edited.py" if dirty else b""]),
                    patch.object(smoke, "_one_post") as send,
                ):
                    result = smoke.run(Namespace(**{**args, **changes}))
                    self.assertEqual(result["status"], "blocked")
                    self.assertFalse(args["ledger"].exists())
                    send.assert_not_called()

    def test_transport_uses_one_fixed_origin_no_redirect_and_bounded_read(self):
        with patch.object(smoke, "HTTPSConnection") as connect:
            client = connect.return_value
            response = client.getresponse.return_value
            response.status = 302
            with self.assertRaises(RuntimeError):
                smoke._post(b"{}", "fixture")
            connect.assert_called_once_with("api.deepseek.com", timeout=20)
            client.request.assert_called_once_with(
                "POST", "/chat/completions", b"{}",
                {"Content-Type": "application/json", "Authorization": "Bearer fixture"},
            )
            response.read.assert_not_called()
            client.close.assert_called_once()
            response.status = 200
            smoke._post(b"{}", "fixture")
            response.read.assert_called_once_with(smoke.MAX_PROVIDER_BYTES + 1)
