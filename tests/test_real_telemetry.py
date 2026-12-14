"""Synthetic failure and timing controls. No network, Docker or inference."""

from copy import deepcopy
from functools import partial
import json
import unittest
from unittest.mock import patch

from aetheros.evaluation.real_metrics import summarize
from aetheros.integrations.hermes import local_qwen as local
from aetheros.workbench.telemetry import spans, totals, usage_of
from scripts import aetheros_real_score as score
from test_agent_workbench import refund, peer
import test_workbench_worker as support


def call_row(number, status, *, missing=False):
    usage = None if missing else {"prompt_tokens": 8, "completion_tokens": 2, "total_tokens": 10}
    report = {
        "provider_attempts": 1, "budget": {"requests": 1}, "live_attempts": 0,
        "request_sha256": "a" * 64, "request_bytes": 100, "usage": usage,
        "provider_ms": 13, "local_inference": {"elapsed_ns": 7_000_000},
    }
    return {"round": number, "source_sha256": None if missing else "c" * 64, "actions": [],
            "proposal": {"execution": str(number), "calls": spans(report, str(number), False),
                         "elapsed_ms": 23},
            "independent": None if missing else {"status": status, "reason": "assertion_mismatch"},
            "development": None}


def item(*rows):
    return {"trace": {"status": "failed", "queue_ms": 300, "active_ms": 100,
                      "elapsed_ms": 400, "rounds": deepcopy(list(rows)), "receipts": 0, "dispatches": 0}}


class Accounting(unittest.TestCase):
    def test_paired_outcomes_missing_second_does_not_inherit_first(self):
        a = call_row(1, "passed")
        b = call_row(1, "failed")
        rows = [item(a, call_row(2, "failed")), item(b, call_row(2, "passed")),
                item(a, call_row(2, None, missing=True)), item(b), item()]
        rows[3]["trace"]["rounds"][0]["development"] = {"status": "passed", "duration_ms": 10}
        result = summarize(rows)
        self.assertEqual((result["planned"], result["started"], result["valid_pairs"]), (5, 4, 3))
        self.assertEqual((result["first_passed"], result["final_passed"]), (2, 1))
        self.assertEqual((result["recovered"], result["regressed"]), (1, 1))
        self.assertEqual((result["recovery_rate"], result["regression_rate"]), (1, 1))
        self.assertEqual(result["development_misses"], 1)
        self.assertEqual((result["repair_calls"], result["metered_calls"]), (3, 6))
        self.assertEqual(result["observed_tokens"]["total_tokens"], 60)
        self.assertIsNone(result["usage"])
        self.assertIsNone(result["tokens_per_success"])
        self.assertIsNone(result["repair_tokens"])

    def test_percentages_and_totals_do_not_treat_missing_as_zero(self):
        failed = call_row(1, "failed")
        data = summarize([item(failed)])
        self.assertIsNone(data["recovery_rate"])
        self.assertIsNone(data["tokens_per_success"])
        self.assertEqual(data["timings"]["load_duration_ms"]["n"], 0)
        self.assertEqual(summarize([item(failed, call_row(2, "passed"))])["tokens_per_success"], 20)
        self.assertIsNone(spans({}, "unsettled", True))
        self.assertIsNone(totals([{"proposal": {"calls": None, "elapsed_ms": None, "execution": "a"},
                                  "actions": []}])["model_calls"])

    def test_no_duplicate_or_malformed_usage(self):
        leg = call_row(1, "passed")
        with self.assertRaises(ValueError):
            totals([leg, leg])
        call = leg["proposal"]["calls"][0]
        for value in (True, -1, 19, 1.1, "1"):
            altered = deepcopy(call)
            altered["usage"]["total_tokens"] = value
            with self.assertRaises(ValueError):
                usage_of([altered])

    def test_missing_native_durations_are_null(self):
        fields = local.timings({"response": {"eval_duration": -1, "load_duration": True}})
        self.assertTrue(all(v is None for v in fields.values()))

    def test_no_grader_before_full_freeze(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        with TemporaryDirectory() as tmp, patch.object(score, "grade") as grader:
            root = Path(tmp)
            (root / "plan.json").write_text("{}")
            with self.assertRaises(ValueError):
                score.score(root, root / "output")
            grader.assert_not_called()
            self.assertFalse((root / "output").exists())


class NativeTrace(unittest.TestCase):
    def test_agent_tool_receipts_and_budget_survive_restart(self):
        w = support.WorkerTests()
        self.addCleanup(w.doCleanups)
        with patch.object(support, "initialize", partial(support.initialize, agent=True)):
            w.setUp()
        messages = refund()
        for m in messages:
            m["response"]["eval_duration"] = 2345
        with patch("scripts.ci.retrieval_transport.connect", peer), patch.object(
                local, "_chat", side_effect=messages) as chat:
            w.submit(23)
            w.reach("awaiting_edit")
            w.decide(False)
            w.reach("denied")
            report = w.queue.trace(w.principal, w.identifier)
            w.restart()
            self.assertEqual(w.queue.trace(w.principal, w.identifier), report)
            self.assertEqual(chat.await_count, 3)
        self.assertEqual((report["version"], report["dispatches"]), (2, 0))
        self.assertEqual(report["totals"]["model_calls"], 3)
        self.assertEqual(report["totals"]["verified_reads"], 2)
        self.assertEqual(report["totals"]["usage"]["total_tokens"], 363)
        p = report["rounds"][0]["proposal"]
        self.assertEqual([c["action"] for c in p["calls"]], ["search", "read", "propose"])
        self.assertEqual(p["calls"][0]["timings_ns"]["eval_duration"], 2345)
        for raw in (w.identifier, w.grant.token, "src/refunds.py", "alice", "replacement", str(w.root)):
            self.assertNotIn(raw, json.dumps(report))


class BatchRecovery(unittest.TestCase):
    def setUp(self):
        self.w = w = support.WorkerTests()
        self.addCleanup(w.doCleanups)
        with patch.object(support, "initialize", partial(support.initialize, local_model=True)):
            w.setUp()
        w.submit()

    def test_recover_after_lost_request_never_enters_provider_again(self):
        from scripts.aetheros_real_batch import drive
        w = self.w
        with patch.object(local, "_chat", side_effect=support.ProcessLoss) as provider:
            with self.assertRaises(support.ProcessLoss):
                drive(w.host, w.worker, w.principal, w.identifier)
            w.restart()
            job = drive(w.host, w.worker, w.principal, w.identifier)
            self.assertEqual(job["status"], "unknown")
            self.assertEqual(provider.await_count, 1)
            trace = w.queue.trace(w.principal, w.identifier)
            self.assertEqual(trace["totals"]["reservations"], 1)
            self.assertIsNone(trace["totals"]["usage"])

    def test_existing_approval_and_terminal_read_are_idempotent(self):
        from scripts import aetheros_real_batch as run
        from test_local_qwen import synthetic
        w = self.w
        with patch.object(local, "_chat", side_effect=synthetic) as provider, patch.object(run, "OWNER", "alice"):
            w.reach("awaiting_edit")
            w.decide()
            w.restart()
            w.development(good=True)
            job = run.drive(w.host, w.worker, w.principal, w.identifier)
            self.assertEqual(job["status"], "published")
            row = run.terminal_row(w.host, w.principal, job)
            self.assertTrue(row["candidates"]["1"].endswith("return 1"))
            self.assertEqual(run.drive(w.host, w.worker, w.principal, w.identifier), job)
            self.assertEqual(len(w.backend.calls), 1)
            self.assertEqual(provider.await_count, 1)
            self.assertEqual(w.queue.trace(w.principal, w.identifier)["totals"]["model_calls"], 1)
