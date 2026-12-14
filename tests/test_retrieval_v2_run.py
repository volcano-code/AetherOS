"""Recompute a full public trial with no live model and no Docker dependency."""

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import aetheros_retrieval_v2 as cli
from test_paired_report import trial


class Reproducibility(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.meta = {"image_id": cli.IMAGE, "worker_sha256": cli.container.worker_digest(),
                    "ollama_sha256": None, "libraries": {}}
        cls.report = cli.build(trial(False), cls.meta, "0"*40, "fixture CPU", dense=False)

    def test_replay_needs_no_model_docker_or_git(self):
        with patch.object(cli.container, "run", side_effect=AssertionError), patch.object(
                cli, "_commit", side_effect=AssertionError):
            result = cli.replay(json.loads(json.dumps(self.report)))
        self.assertEqual(set(result["summary"]), {"S", "L", "F"})
        self.assertEqual(result["status"], "passed")

    def test_rehashed_edits_still_fail_semantic_replay(self):
        for field in ("timing", "profile", "order", "worker", "row", "mode", "extra"):
            report = deepcopy(self.report)
            if field == "timing":
                report["timing"]["F"]["warm_us"]["p50"] = 0
            elif field == "profile":
                report["profile"]["bytes"] = 4000
            elif field == "order":
                report["trial"]["slots"].reverse()
            elif field == "worker":
                report["runtime"]["worker_sha256"] = "e"*64
            elif field == "row":
                report["rows"][0]["kept"] = True
            elif field == "mode":
                report["mode"] = "bge"
            else:
                report["unexpected"] = True
            report.pop("sha256")
            report["sha256"] = cli.digest(report)
            with self.subTest(field=field), self.assertRaises(ValueError):
                cli.replay(report)

    def test_existing_output_is_rejected_before_start(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "result.json"
            path.write_text("existing")
            with patch.object(cli.container, "run", side_effect=AssertionError) as run:
                with self.assertRaises(ValueError):
                    cli.measure(path, dense=True)
                run.assert_not_called()
            self.assertEqual(path.read_text(), "existing")

    def test_reject_private_or_malformed_arguments_on_replay(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "input.json"
            path.write_text('{"a":0,"a":1}')
            with self.assertRaises(ValueError):
                cli.read(path)
            path.write_bytes(b" " * (cli.LIMIT + 1))
            with self.assertRaises(ValueError):
                cli.read(path)

    def test_runtime_failure_has_a_bounded_reason_without_disclosing_inputs(self):
        from contextlib import redirect_stdout
        from io import StringIO
        out = StringIO()
        with patch.object(cli, "measure", side_effect=TimeoutError("PRIVATE")):
            with patch.object(cli.signal, "signal"), redirect_stdout(out):
                self.assertEqual(cli.main(["compare", "--output", "example.json"]), 1)
        self.assertEqual(json.loads(out.getvalue()), {"status": "blocked", "reason": "timeout"})
