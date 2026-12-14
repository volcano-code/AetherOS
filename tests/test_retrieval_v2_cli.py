"""Use only public inputs and temporary stand-ins, including for negative controls."""

from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import aetheros_retrieval_split as cli


class Commitments(unittest.TestCase):
    def setUp(self):
        self.stage = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.private = self.stage / "DO_NOT_PRINT.holdout.json"
        self.private.write_bytes(b"DO_NOT_PRINT")
        self.private.chmod(0o600)

    def call(self, *args, expected=1):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            self.assertEqual(cli.main(list(map(str, args))), expected)
        self.assertEqual(stderr.getvalue(), "")
        self.assertNotIn("DO_NOT_PRINT", stdout.getvalue())
        result = json.loads(stdout.getvalue())
        if expected:
            self.assertEqual(result, {"status": "failed"})
        return result

    def test_public_check_never_reads_holdout_or_scores(self):
        with patch.object(cli, "private_bytes", side_effect=AssertionError):
            report = self.call("check", expected=0)
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["development"]["families"], 12)
        self.assertEqual(report["development"]["queries"], 24)
        self.assertEqual(report["development"]["gold_statements"], 15)
        self.assertEqual(report["development"]["categories"],
                         {"terminology": 3, "distractor": 3, "dual": 3, "budget": 3})
        self.assertEqual(report["model_calls"], 0)
        self.assertIsNone(report["scores"])
        self.assertIs(report["holdout_verified"], False)
        lock = json.loads(cli.LOCK.read_bytes())
        self.assertEqual(set(lock), {"version", "split", "families", "queries", "sha256",
                                     "development_sha256", "protocol_sha256"})
        self.assertEqual((lock["families"], lock["queries"]), (12, 24))
        self.assertEqual(sha256(cli.DEV.read_bytes()).hexdigest(), lock["development_sha256"])
        self.assertEqual(sha256(cli.PROTOCOL.read_bytes()).hexdigest(), lock["protocol_sha256"])

    def test_private_path_and_parser_errors_cannot_leak(self):
        for args in (("verify", "--private-file", self.private),
                     ("check", "--private-file", self.private),
                     ("verify", "--private-file", cli.DEV),
                     ("verify", "--private-file", self.private.with_name("DO_NOT_PRINT")),
                     ("check", "--DO_NOT_PRINT")):
            with self.subTest(command=args[0]):
                self.call(*args)
        with self.assertRaises(ValueError):
            cli.read_private(cli.DEV)

    def test_wrong_digest_rejected_before_private_decode(self):
        calls = []
        original = cli.decode

        def trace(raw, split):
            calls.append(split)
            return original(raw, split)

        with patch.object(cli, "decode", side_effect=trace):
            self.call("verify", "--private-file", self.private)
        self.assertNotIn("holdout", calls)

    def test_seal_rejects_wrong_digest_before_decode_or_lock_creation(self):
        destination = self.stage / "new.lock.json"
        with patch.object(cli, "LOCK", destination), patch.object(
            cli, "decode", wraps=cli.decode
        ) as decode:
            self.call("seal", "--private-file", self.private)
        self.assertFalse(destination.exists())
        self.assertNotIn("holdout", [call.args[1] for call in decode.call_args_list])

    def test_only_question_and_snapshot_can_cross_the_ranker_boundary(self):
        with patch("aetheros.retrieval.v2.corpus.requests",
                   return_value=({"gold": "DO_NOT_PRINT"}, {})):
            self.call("check")

    def test_lock_private_path_permissions_and_exclusive_creation(self):
        self.assertEqual(cli.read_private(self.private), b"DO_NOT_PRINT")
        link = self.stage / "alias"
        link.symlink_to(self.private)
        with self.assertRaises((OSError, ValueError)):
            cli.read_private(link)
        self.private.chmod(0o644)
        with self.assertRaises(ValueError):
            cli.read_private(self.private)
        self.private.chmod(0o600)
        self.stage.chmod(0o755)
        with self.assertRaises(ValueError):
            cli.read_private(self.private)
        self.stage.chmod(0o700)
        lock = self.stage / "locked"
        lock.write_bytes(b"original")
        with patch.object(cli, "LOCK", lock), patch.object(
            cli, "private_bytes", wraps=cli.private_bytes
        ) as reader:
            self.call("seal", "--private-file", self.private)
            reader.assert_not_called()
        self.assertEqual(lock.read_bytes(), b"original")

    def test_private_material_in_another_checkout_is_rejected(self):
        marker = self.stage / ".git"
        marker.write_text("gitdir: elsewhere")
        with self.assertRaises(ValueError):
            cli.read_private(self.private)

    def test_public_bytes_and_lock_pin_cannot_drift(self):
        for constant in ("DEV", "PROTOCOL", "LOCK"):
            source = getattr(cli, constant)
            copy = self.stage / source.name
            copy.write_bytes(source.read_bytes() + b" ")
            with self.subTest(name=constant), patch.object(cli, constant, copy):
                self.call("check")
        other = json.loads(cli.LOCK.read_bytes())
        other["sha256"] = "f" * 64
        copy.write_bytes(cli.document(other))
        with patch.object(cli, "LOCK", copy):
            self.call("check")

    def test_a_renamed_copy_of_public_families_cannot_be_sealed(self):
        raw = json.loads(cli.DEV.read_bytes())
        raw["split"] = "holdout"
        for index, row in enumerate(raw["families"]):
            row["id"] = f"other_{index}"
            row["rule"] = f"alternate_{index}"
        dev = cli.decode(cli.DEV.read_bytes(), "development")
        duplicate = cli.decode(cli.document(raw), "holdout")
        with self.assertRaises(ValueError):
            cli.screen(dev, duplicate)

    def test_cli_outside_checkout_uses_only_pinned_public_inputs(self):
        proc = subprocess.run([sys.executable, "-IB", cli.__file__, "check"],
                              capture_output=True, cwd=self.stage, timeout=15, check=True)
        self.assertEqual(proc.stderr, b"")
        self.assertEqual(json.loads(proc.stdout), self.call("check", expected=0))
