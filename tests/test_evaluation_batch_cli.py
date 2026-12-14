"""Public CLI contracts do not require a submodule, daemon, model or credentials."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import aetheros_eval_batch as cli, aetheros_eval_split as split


class BatchCommandTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.output = root / "report.json"
        self.args = ["run", "--image-id", "sha256:" + "0" * 64,
                     "--test-image-id", "sha256:" + "1" * 64, "--output", str(self.output)]
        self.enterContext(patch.object(cli, "revision", return_value=("0" * 40, False)))

    def invoke(self, args, status):
        buf = StringIO()
        with redirect_stdout(buf), redirect_stderr(buf):
            self.assertEqual(cli.main(args), status)
        return buf.getvalue()

    def test_both_code_pins_and_frozen_cases_are_checked_before_replay(self):
        self.assertNotEqual(split.FROZEN_SHA, split.RUNTIME_SHA)
        self.assertEqual(split.check_public()["development_manifest_sha256"], split.FROZEN_SHA)
        for name in ("MANIFEST", "SEAL", "RUNTIME"):
            with self.subTest(name=name), patch.object(split, name) as source:
                source.read_bytes.return_value = b"{}"
                with self.assertRaises(ValueError):
                    split.check_public()
        for name in ("aetheros/tasks/repair.py", "aetheros/evaluation/oracle.py"):
            generated = split.development_manifest()
            generated["protocol"]["code_sha256"][name] = "a"*64
            with patch.object(split, "development_manifest", return_value=generated):
                with self.assertRaises(ValueError):
                    split.check_public()

    def test_missing_runtime_keeps_durable_plan_and_replay_needs_no_docker(self):
        with patch.object(cli, "preflight", side_effect=OSError("PRIVATE")), patch.object(cli, "run_trial") as run:
            log = self.invoke(self.args, 1)
            run.assert_not_called()
        raw = self.output.read_text()
        self.assertEqual(json.loads(raw)["context"]["manifest_sha256"], split.RUNTIME_SHA)
        self.assertNotIn("PRIVATE", log + raw)
        report = json.loads(raw)
        self.assertEqual(report["summary"]["statuses"], {"blocked": 10})
        self.assertEqual(report["context"]["real_inference"], "not_run")
        with patch.object(cli, "preflight") as checks:
            self.invoke(["replay", "--input", str(self.output)], 0)
            checks.assert_not_called()
        self.invoke(self.args, 1)
        self.assertEqual(self.output.read_text(), raw)

    def test_mutated_context_and_invalid_json_cannot_replay(self):
        with patch.object(cli, "preflight", return_value=False):
            self.invoke(self.args, 1)
        doc = json.loads(self.output.read_bytes())
        doc["context"]["provider"] = "live"
        for data in (json.dumps(doc), '{"a":1,"a":0}', "RAW_PRIVATE"):
            self.output.write_text(data)
            log = self.invoke(["replay", "--input", str(self.output)], 1)
            self.assertNotIn("RAW_PRIVATE", log)

    def test_no_remote_or_holdout_switch(self):
        for option in ("--live", "--private-file", "--provider", "--task"):
            with self.assertRaises(SystemExit):
                self.invoke(self.args + [option, "any"], 1)

    def test_non_executable_interpreter_blocks_all_attempts_before_docker(self):
        from types import SimpleNamespace
        config = SimpleNamespace(hermes_python=Path(__file__), image_id="same", test_image_id="same")
        with patch.object(cli, "verify_hermes_checkout"), patch.object(
            cli.subprocess, "check_output", return_value=b"same"
        ) as inspect:
            self.assertFalse(cli.preflight(config))
        inspect.assert_not_called()
