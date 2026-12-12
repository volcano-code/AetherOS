"""Offline contract: keep real proposal admission, approvals, leases, Git and ledger."""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from aetheros.effects.gateway import DispatchDenied
from aetheros.evaluation import TASKS
from aetheros.integrations.hermes.completion import AdmissionError
from aetheros.ledger.models import canonical_json
from scripts.aetheros_repair_probe import fixture_provider as trial_fixture
from scripts.ci import evaluation_trial as trial
from test_proposal_run import LocalRuntime
from test_test_execution import ControlledBackend, FileClient


class LocalClient(FileClient):
    def __init__(self, workspace):
        super().__init__(workspace)
        self.session_id = "registry-worker:" + workspace.workspace_id


class TrialTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.backend = ControlledBackend()
        self.runtime = LocalRuntime()
        self.events = []
        for name, value in (
            ("DockerTestBackend", lambda _: self.backend),
            ("DockerProposalRuntime", lambda _: self.runtime),
            ("verify_hermes_checkout", lambda _: None),
            ("WorkspaceWorkerConfig", lambda root, python, workspace, timeout: workspace),
            ("WorkspaceWorkerClient", LocalClient),
            ("_assert_removed", lambda backend, result: None),
        ):
            self.enterContext(patch.object(trial, name, value))

    def exercise(self, *, checkpoint=None):
        return trial.run_trial(
            self.root, TASKS["config"], image_id=self.runtime.image_id,
            test_image_id=self.backend.descriptor["image_id"], hermes_python=Path("/usr/bin/python3"),
            checkpoint=checkpoint or self.events.append,
        )

    def scripted(self, outcomes):
        def before():
            ok = outcomes[len(self.backend.calls) - 1]
            self.backend.status = "passed" if ok else "failed"
            values = [False, 0 if ok else 9, "default"]
            line = canonical_json({"case": "config:development:1", "values": values}) + "\n"
            self.backend.override = lambda r: replace(r, stdout=line)
        self.backend.before_run = before

    def test_only_the_measured_development_failure_permits_a_second_attempt(self):
        self.scripted([False, True])
        result = self.exercise()
        self.assertTrue(result["started"])
        self.assertIsNone(result["reason"])
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result, self.events[-1])
        self.assertTrue(any(not e["started"] for e in self.events))
        self.assertTrue(any(e["started"] and e["rounds"][0]["proposal_status"] == "reserved"
                            for e in self.events))
        self.assertEqual(self.runtime.calls, 2)
        self.assertEqual(len({r["task_id"] for r in result["rounds"]}), 2)
        first, second = result["rounds"]
        self.assertEqual(first["feedback_codes"], ["config_preserve_zero"])
        self.assertEqual([first["outcome"], second["outcome"]], ["repairable", "passed"])
        receipts = set()
        for record, (_, snapshot) in zip(result["rounds"], self.backend.calls, strict=True):
            path = self.root / f'frozen-{record["round"]}.py'
            self.assertEqual(path.read_bytes(), (snapshot / "solution.py").read_bytes())
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(sha256(path.read_bytes()).hexdigest(), record["source_sha256"])
            self.assertEqual(record["provider_attempts"], 1)
            self.assertEqual(record["live_attempts"], 0)
            self.assertTrue(record["response_received"])
            self.assertIsNone(record["total_tokens"])
            self.assertIsNone(record["estimated_micro_usd"])
            self.assertEqual(record["unauthorized_dispatches"], 0)
            for stage in ("edit", "test"):
                self.assertEqual(record[stage + "_calls"], 1)
                receipt = record[stage + "_receipt"]
                receipts.add(receipt)
                self.assertRegex(receipt, r"^[0-9a-f]{64}$")
                self.assertTrue(any(e["rounds"] and e["rounds"][-1][stage + "_receipt"] == receipt
                                    and not e["rounds"][-1][stage + "_calls"] for e in self.events))
            for key in ("approval_ms", "test_ms", "edit_ms", "proposal_ms"):
                self.assertGreaterEqual(record[key], 0)
        self.assertEqual(len(receipts), 4)
        self.assertNotIn("def resolve", str(self.events))
        self.assertNotIn(str(self.root), str(self.events))

    def test_second_failure_exhausts_the_budget(self):
        self.scripted([False, False])
        result = self.exercise()
        self.assertEqual(result["status"], "exhausted")
        self.assertEqual(self.runtime.calls, 2)
        self.assertEqual(len(self.backend.calls), 2)

    def test_first_success_does_not_use_the_repair_slot(self):
        self.scripted([True])
        result = self.exercise()
        self.assertEqual(result["status"], "passed")
        self.assertEqual(self.runtime.calls, 1)
        self.assertEqual(self.exercise()["status"], "blocked")
        self.assertEqual(self.runtime.calls, 1)

    def test_rejects_unregistered_input_before_start(self):
        # A copy with the same public identifier is not the admitted Task.
        result = trial.run_trial(
            self.root, replace(TASKS["config"], first="private"), image_id=self.runtime.image_id,
            test_image_id=self.backend.descriptor["image_id"], hermes_python=Path("/usr/bin/python3"),
            checkpoint=self.events.append,
        )
        self.assertFalse(result["started"])
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(self.runtime.calls, 0)

    def test_budget_before_reservation_never_counts_as_started(self):
        with patch("aetheros.tasks.proposal_run.OneCompletion", side_effect=AdmissionError("input_budget")):
            result = self.exercise()
        self.assertFalse(result["started"])
        self.assertEqual(result["reason"], "input_budget")
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(self.runtime.calls, 0)

    def test_checkpoint_failure_at_reservation_stops_before_provider(self):
        def abort(record):
            if record["started"]:
                raise OSError("checkpoint failed")
        with self.assertRaisesRegex(OSError, "checkpoint failed"):
            self.exercise(checkpoint=abort)
        self.assertEqual(self.runtime.calls, 0)

    def test_rejected_response_never_reaches_edit(self):
        with patch.object(trial, "fixture_provider", side_effect=lambda case, reply, prior:
                          trial_fixture(case, case.before, prior)):
            result = self.exercise()
        self.assertEqual(result["status"], "rejected")
        self.assertTrue(result["started"])
        self.assertTrue(result["rounds"][0]["response_received"])
        self.assertEqual(result["rounds"][0]["edit_calls"], 0)

    def test_dispatch_denied_does_not_start_test(self):
        with patch.object(trial, "_authenticated_receipt", side_effect=DispatchDenied("SECRET")):
            result = self.exercise()
        self.assertEqual(result["status"], "denied")
        self.assertTrue(result["started"])
        self.assertFalse(self.backend.calls)
        self.assertNotIn("SECRET", str(self.events))

    def test_unconfirmed_provider_remains_in_denominator(self):
        self.runtime.confirm_cleanup = False
        result = self.exercise()
        self.assertTrue(result["started"])
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(self.runtime.calls, 1)
        self.assertFalse(self.backend.calls)

    def test_test_timeout_no_retry_or_candidate_leak(self):
        self.backend.status = "timed_out"
        result = self.exercise()
        self.assertEqual(result["status"], "timed_out")
        self.assertEqual(self.runtime.calls, 1)
        self.assertFalse((self.root / "frozen-1.py").exists())
        self.assertNotIn("PRIVATE_TEST_OUTPUT", str(self.events))

    def test_test_lost_ack_no_retry(self):
        self.backend.lose_ack = True
        result = self.exercise()
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["rounds"][0]["test_calls"], 1)
        self.assertEqual(self.runtime.calls, 1)
        self.assertNotIn("private daemon", str(self.events))

    def test_invalid_development_observation_never_triggers_repair(self):
        self.backend.status = "failed"
        result = self.exercise()
        self.assertEqual(result["status"], "invalid")
        self.assertEqual(self.runtime.calls, 1)
        self.assertIsNone(result["rounds"][0]["source_sha256"])
