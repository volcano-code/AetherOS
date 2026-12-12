"""The batch coordinator never selects a repair using independent observations."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from aetheros.evaluation import Grade
from aetheros.evaluation.batch import collect, replay
from aetheros.testing.backend import DockerTestBackend
from scripts.ci.evaluation_trial import new_round


def digest(data):
    return sha256(data.encode()).hexdigest()


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "run.json"
        self.backend = DockerTestBackend("sha256:" + "f" * 64)
        self.paths = set()
        self.calls = 0
        self.graded = []
        self.context = {
            "commit": "d" * 40, "dirty": True, "model_image_id": "sha256:" + "a" * 64,
            "manifest_sha256": "5" * 64,
        }

    def trial(self, root, task, *, checkpoint):
        self.calls += 1
        self.paths.add(root)
        row = {"status": "running", "started": True, "reason": None,
               "base_commit": "c" * 40, "rounds": []}
        for number in (1, 2):
            record = new_round(number, str(uuid4()))
            row["rounds"].append(record)
            record["proposal_status"] = "reserved"
            checkpoint(deepcopy(row))
            ok = task.slug in ("labels", "pagination") or (number == 2 and task.slug != "timezone")
            if task.slug == "pagination":
                source = task.reference
            else:
                source = task.equivalent if ok and number == 2 else task.first
            (root / f"frozen-{number}.py").write_text(source)
            record.update(
                proposal_status="accepted", provider_attempts=1, live_attempts=0, response_received=True,
                proposal_ms=20, approval_ms=1, edit_ms=4, test_ms=10, edit_calls=1, test_calls=1,
                source_sha256=digest(source), snapshot_digest=digest(str(uuid4())),
                evidence_digest=digest(str(uuid4())), edit_receipt=digest(str(uuid4())),
                test_receipt=digest(str(uuid4())), test_status="passed" if ok else "failed",
                feedback_codes=[] if ok else [task.development_codes[0]],
                outcome="passed" if ok else ("repairable" if number == 1 else "exhausted"),
            )
            if ok:
                break
        row.update(status=record["outcome"], reason=None if ok else "assertion_mismatch")
        return row

    def grader(self, task, source, backend):
        self.graded.append((task.slug, source))
        ok = source in (task.equivalent, task.reference)
        n = len(task.independent.outcomes)
        return Grade(task.slug, "independent", "passed" if ok else "failed",
                     "all_matched" if ok else "assertion_mismatch", n, n if ok else 0,
                     task.manifest()["oracle_sha256"], digest(source), str(uuid4()), backend.digest, 2)

    def run_batch(self, **kwargs):
        return collect(self.path, self.context, self.backend, kwargs.pop("trial", self.trial),
                       grader=kwargs.pop("grader", self.grader), **kwargs)

    def test_plan_is_durable_then_all_attempts_freeze_before_any_grades(self):
        reads = []

        def inspect(root, case, checkpoint):
            state = json.loads(self.path.read_bytes())
            reads.append(len(state["trials"]))
            return self.trial(root, case, checkpoint=checkpoint)

        def grade(task, source, backend):
            state = json.loads(self.path.read_bytes())
            reads.append((self.calls, len(state["freeze_sha256"])))
            return self.grader(task, source, backend)

        result = self.run_batch(trial=inspect, grader=grade)
        self.assertEqual(result["status"], "passed")
        self.assertEqual(reads, [10] * 10 + [(10, 64)] * 18)
        self.assertEqual(len(self.paths), 10)
        self.assertFalse(any(root.exists() for root in self.paths))
        self.assertEqual(result["summary"], replay(json.loads(self.path.read_bytes())))
        s = result["summary"]
        self.assertEqual((s["planned"], s["started"], s["first_passed"], s["final_passed"]),
                         (10, 10, 1, 8))
        self.assertEqual((s["improved"], s["regressed"], s["repairs"], s["development_misses"]),
                         (7, 0, 8, 1))
        self.assertEqual(s["provider_attempts"], 18)
        self.assertEqual(s["durations_ms"]["proposal_ms"], {"n": 18, "p50": 20, "p95": 20})
        for key in ("total_tokens", "estimated_micro_usd", "billed_cost"):
            self.assertIsNone(s[key])
        self.assertNotIn("def resolve", self.path.read_text())
        with self.assertRaises(FileExistsError):
            self.run_batch()
        self.assertEqual(self.calls, 10)

    def test_preflight_failure_preserves_all_unstarted_tasks(self):
        result = self.run_batch(preflight=lambda: False)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["summary"]["started"], 0)
        self.assertEqual(result["summary"]["statuses"], {"blocked": 10})
        self.assertEqual(self.calls, 0)
        self.assertFalse(self.graded)

    def test_post_reservation_failures_remain_in_denominator_and_never_leak_text(self):
        outcomes = iter(["blocked", "denied", "timed_out", "unknown", "rejected"] + ["error"] * 5)

        def fail(root, task, checkpoint):
            code = next(outcomes)
            item = {"status": "blocked", "reason": "input_budget", "base_commit": None,
                    "started": False, "rounds": []}
            if code == "blocked":
                return item
            row = new_round(1, str(uuid4()))
            row["proposal_status"] = "reserved"
            item.update(started=True, rounds=[row], status="running", reason=None)
            checkpoint(deepcopy(item))
            if code == "error":
                raise RuntimeError("PRIVATE_SECRET")
            item.update(status=code, reason="unconfirmed")
            return item

        result = self.run_batch(trial=fail)
        summary = replay(result)
        self.assertNotIn("PRIVATE_SECRET", self.path.read_text())
        self.assertEqual(summary["started"], 9)
        self.assertEqual(summary["statuses"], {
            "unknown": 6, "blocked": 1, "timed_out": 1, "denied": 1, "rejected": 1,
        })
        self.assertIsNone(summary["provider_attempts"])
        self.assertEqual(result["status"], "failed")

    def test_unknown_keys_or_raw_diagnostics_are_never_public(self):
        def malformed(root, task, checkpoint):
            data = self.trial(root, task, checkpoint=checkpoint)
            data["rounds"][0]["stderr"] = "PRIVATE_SECRET"
            return data
        result = self.run_batch(trial=malformed)
        self.assertEqual(result["status"], "failed")
        self.assertNotIn("PRIVATE_SECRET", self.path.read_text())
        self.assertEqual(result["summary"]["started"], 10)

    def test_frozen_source_change_blocks_grading_and_does_not_repeat_attempts(self):
        def changed(root, task, checkpoint):
            item = self.trial(root, task, checkpoint=checkpoint)
            (root / "frozen-1.py").write_text("SECRET")
            return item
        result = self.run_batch(trial=changed)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(len(self.graded), 8)
        self.assertEqual(result["summary"]["oracle_planned"], 18)
        self.assertEqual(result["summary"]["oracle_runs"], 8)
        self.assertEqual(result["summary"]["oracle_reasons"]["snapshot_unverified"], 10)
        self.assertEqual(result["summary"]["oracle_errors"], 10)
        self.assertEqual(result["summary"]["improved"], 0)
        self.assertEqual(result["summary"]["unpaired"], 10)
        self.assertEqual(self.calls, 10)

    def test_detached_oracle_cannot_count_as_success(self):
        from dataclasses import replace

        def wrong(task, source, backend):
            return replace(self.grader(task, source, backend), source_sha256="1" * 64)

        result = self.run_batch(grader=wrong)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["summary"]["oracle_errors"], 18)
        self.assertEqual(result["summary"]["final_passed"], 0)

    def test_replay_detects_omissions_changed_results_and_fake_totals(self):
        result = self.run_batch()
        for kind in ("omitted", "score", "summary", "forged", "reused", "interrupt", "elapsed", "extra"):
            altered = deepcopy(result)
            trial = altered["trials"][0]
            if kind == "interrupt":
                altered["status"] = "interrupted"
            elif kind == "elapsed":
                altered["total_ms"] += 1
            elif kind == "extra":
                altered["PRIVATE"] = "secret"
            elif kind == "omitted":
                altered["trials"].pop()
            elif kind == "score":
                trial["rounds"][0]["independent"]["matched"] = 0
            elif kind == "summary":
                altered["summary"]["started"] = 9
            elif kind == "reused":
                trial["rounds"] *= 2
            else:
                trial["started"] = False
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                replay(altered)

    def test_keyboard_interrupt_is_not_reported_as_completion_or_retried(self):
        def stop(root, task, checkpoint):
            self.trial(root, task, checkpoint=checkpoint)
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.run_batch(trial=stop)
        result = json.loads(self.path.read_bytes())
        self.assertEqual(result["status"], "interrupted")
        self.assertEqual(result["summary"]["started"], 1)
        self.assertEqual(result["summary"]["statuses"], {"unknown": 1, "not_started": 9})
        self.assertEqual(self.calls, 1)
        self.assertFalse(self.graded)

    def test_checkpoint_cannot_erase_a_committed_second_reservation(self):
        def broken(root, case, checkpoint):
            item = self.trial(root, case, checkpoint=checkpoint)
            if len(item["rounds"]) == 2:
                item["rounds"].pop()
                item.update(status="unknown", reason="unconfirmed")
            return item

        result = self.run_batch(trial=broken)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["summary"]["reservations"], 18)
        self.assertEqual(result["summary"]["statuses"]["unknown"], 8)

    def test_failed_checkpoint_never_runs_the_next_task(self):
        from unittest.mock import patch
        from aetheros.evaluation.batch import _publish

        def disk_full(path, data, **kwargs):
            if data["status"] != "planned":
                raise OSError("disk full")
            _publish(path, data, **kwargs)

        with patch("aetheros.evaluation.batch._publish", side_effect=disk_full):
            with self.assertRaises(OSError):
                self.run_batch()
        self.assertEqual(self.calls, 1)
        self.assertEqual(json.loads(self.path.read_bytes())["status"], "planned")
