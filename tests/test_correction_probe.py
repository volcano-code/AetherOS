"""No model, network, Docker, or generated code execution in these fixture tests."""

import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from scripts import aetheros_correction_probe as probe
from aetheros.ledger.models import canonical_json
from aetheros.history.snapshot import digest


def stub(response):
    async def model(goal, *, system):
        runtime = dict(requests=1, termination_confirmed=True, cleanup_confirmed=True,
                       session_sha256=digest(response.encode()))
        obs = dict(response_sha256=digest(response.encode()), done_reason="stop",
                   ollama_version="0.0.0", elapsed_ns=1)
        metrics = dict(usage_source="ollama", local_inference=obs,
                       usage=dict(prompt_tokens=1, completion_tokens=1, total_tokens=2),
                       provider_attempts=1, live_attempts=0, provider_ms=1,
                       estimated_micro_usd=None, price_basis=None, billed_cost=None)
        return dict(runtime=runtime, metrics=metrics, prompt_sha256=digest(goal.encode()),
                    response=response)
    return model


REFLECTION = canonical_json(dict(evidence="Zero was replaced by the default.",
                                 failed_assumption="Zero means missing.",
                                 alternative="Check explicitly for None."))
CORRECT = canonical_json(dict(action="edit", start="2", end="2",
                              replacement="return default if value is None else value"))


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.config = probe.policy()
        self.execute = self.enterContext(patch.object(probe.admit_runner, "execute", side_effect=self.fake_run))
        self.rethink = self.enterContext(patch.object(probe.receipt_v2, "generate", side_effect=stub(REFLECTION)))
        self.correct = self.enterContext(patch.object(probe.edit_turn, "generate", side_effect=stub(CORRECT)))

    def fake_run(self, image, files, target):
        self.assertEqual((image, target), (probe.PYTEST_IMAGE, probe.TARGET))
        module = files[target]
        self.assertNotIn(b"42", module)
        independent = b"42" in files["independent.py"]
        if independent:
            self.assertTrue(self.rethink.called)
            self.assertTrue(self.correct.called)
        values = {
            probe.SOURCE: ([None, 0, 4], [0, None, None, -7, 13]),
            b"def resolve_count(value, default):\n    return value or default\n":
                ([7, 8, 4], [-2, 0, 42, -7, 13]),
            b"def resolve_count(value, default):\n    return default if value is None else value\n":
                ([7, 0, 4], [0, 0, 42, -7, 13]),
        }
        return values[module][independent], dict(run_id=str(uuid4()), revision=digest(module),
                                                duration_ms=5)

    def test_counterexample_and_replay_without_inference(self):
        record = asyncio.run(probe.exercise(self.config))
        self.assertTrue(record["recovered"])
        self.assertEqual([x["matched"] for x in record["tests"]], [2, 2, 3, 3, 4, 5])
        for call in (self.rethink, self.correct):
            request = json.loads(call.call_args.args[0])
            failure = request["failure"]
            self.assertTrue(failure["executed"])
            self.assertEqual(failure["category"], "regression")
            self.assertEqual(failure["candidate_observations"][0],
                             dict(input="resolve_count(0, 8)", actual="8", expected="0"))
            self.assertNotIn("42", call.call_args.args[0])
        self.assertEqual(request["alternative"], "Check explicitly for None.")
        self.assertEqual(request["discard"], "Zero means missing.")
        self.assertEqual(asyncio.run(probe.exercise(self.config, record)), record)
        self.rethink.assert_awaited_once()
        self.correct.assert_awaited_once()
        self.assertEqual(self.execute.call_count, 12)

    def test_repeated_attempt_not_counted(self):
        self.correct.side_effect = stub(probe.SEED)
        record = asyncio.run(probe.exercise(self.config))
        self.assertFalse(record["recovered"])
        self.assertEqual(record["attempts"][-1]["reason"], "duplicate_edit")
        self.assertEqual(self.execute.call_count, 4)

    def test_changed_observation_fails_closed(self):
        record = asyncio.run(probe.exercise(self.config))
        record["tests"][1]["examples"][1]["actual"] = "0"
        with self.assertRaisesRegex(ValueError, "changed isolated observation"):
            asyncio.run(probe.exercise(self.config, record))
        self.rethink.assert_awaited_once()

    def test_verify_cannot_start_model_for_null_receipt(self):
        with TemporaryDirectory() as directory:
            (Path(directory) / "report.json").write_bytes(b"null")
            with patch.object(probe.sys, "argv", ["probe", "verify", "--dir", directory,
                                                  "--report-sha256", digest(b"null")]):
                with self.assertRaisesRegex(ValueError, "expected probe report"):
                    probe.main()
        self.rethink.assert_not_awaited()
        self.correct.assert_not_awaited()
