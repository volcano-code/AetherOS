"""Approvals for full-repository retry are deliberately separate from the evaluation budget."""

import json
from threading import Event
import unittest
from unittest.mock import patch
from uuid import uuid4

import test_nineteen_policy as prior
import test_21_resolution as projects
from test_21_native import stats
from aetheros.approvals import ApprovalError
from aetheros.history.admit_runner import fingerprint, hashes
from aetheros.workbench import linked_jobs, native_tests
from aetheros.workbench.local_jobs import LocalJobs, STREAM

GOOD = dict(expression="current + extra")
ALTERNATE = dict(expression="current + extra if extra else current")


def completed(plan, sources, failed=0, **extras):
    data = stats(
        failed,
        environment=native_tests.environment(plan),
        source=fingerprint(hashes(sources)),
        image=native_tests.PYTEST_IMAGE,
        cleaned=True,
        exited=True,
        backend=native_tests.DockerTestBackend(
            native_tests.PYTEST_IMAGE, limits=native_tests.LIMITS
        ).digest,
        outcomes=fingerprint(["fixture", failed]),
        duration_ms=12,
        failures=["tests/test_stock.py::test_units"] if failed else [],
    )
    return dict(data, **extras)


class SecondReview(unittest.TestCase):
    setUp = projects.ResolutionJobs.setUp
    refresh = projects.ResolutionJobs.refresh
    wait = projects.ResolutionJobs.wait
    send = projects.ResolutionJobs.send

    def start(self):
        body = dict(
            action="recover",
            repo=self.repo.key,
            issue="add_units",
            id=uuid4().hex,
            model="q8",
            examples=json.dumps(prior.QUANTITY),
        )
        with prior.offline([prior.DIAG, GOOD]):
            self.send(body)
            review = self.wait("review")
        self.assertNotIn("examples", json.dumps(self.send()["jobs"]))
        return review

    def failed(self):
        review = self.start()
        with patch.object(native_tests, "run", side_effect=lambda p, s: completed(p, s, 1)) as run:
            self.send(dict(review, action="test"))
            self.wait("failed")
            self.assertEqual(run.call_count, 2)
        return dict(review, action="revise", proposal=uuid4().hex)

    def test_approved_failure_superseded_atomically_new_diff_needs_new_approval(self):
        self.assertEqual(self.send()["recovery_policy"]["version"], "R4-22")
        request = self.failed()
        self.refresh()
        with (
            prior.offline([prior.DIAG, ALTERNATE]) as prompts,
            patch.object(native_tests, "run") as run,
        ):
            self.send(request)
            child = self.wait("review")
            self.assertFalse(run.called)
            self.send(request, status=409)
            self.send(dict(request, proposal=uuid4().hex), status=409)
            self.send(dict(action="test", id=request["id"], binding=request["binding"]), status=409)
            self.send(dict(child, action="test", binding=request["binding"]), status=409)
            self.assertFalse(run.called)
        self.assertIn("tests/test_stock.py::test_units", prompts[1]["context"])
        new, old = self.send()["jobs"][:2]
        self.assertEqual(new["round"], 2)
        self.assertEqual(new["id"], request["proposal"])
        self.assertEqual(new["parent"], old["id"])
        self.assertEqual(old["status"], "superseded")
        self.assertNotEqual(old["attempts"][0]["diff"], new["attempts"][0]["diff"])
        self.assertEqual(
            new["attempts"][0]["summary"]["correction"]["repository"],
            old["attempts"][0]["native_receipt"],
        )
        self.assertNotIn("examples", json.dumps([new, old]))
        self.assertNotIn("native_feedback", json.dumps(new))
        events = self.queue.store.verify_stream(STREAM)
        self.assertEqual(
            [item.event_type for item in events[-3:]],
            ["project.supersede", "project.revise", "project.settled"],
        )

        def check(p, s):
            return completed(p, s, int(s == p.parent))

        self.refresh()
        with patch.object(native_tests, "run", side_effect=check) as run:
            self.send(dict(child, action="test"))
            self.wait("passed")
            self.send(dict(child, action="test"), status=409)
            self.assertEqual(run.call_count, 2)
        self.assertEqual((self.path / "stock.py").read_text(), "uncommitted\n")

    def test_failed_revision_stops_and_cannot_roll_over_to_a_third_round(self):
        request = self.failed()
        with prior.offline([prior.DIAG, ALTERNATE]):
            self.send(request)
            child = self.wait("review")
        with patch.object(native_tests, "run", side_effect=lambda p, s: completed(p, s, 1)) as run:
            self.send(dict(child, action="test"))
            self.wait("failed")
            self.send(dict(child, action="revise", proposal=uuid4().hex), status=409)
            self.assertEqual(run.call_count, 2)

    def test_generation_never_inherits_permission_and_may_be_denied(self):
        request = self.failed()
        with (
            prior.offline([prior.DIAG, GOOD, ALTERNATE]) as sent,
            patch.object(native_tests, "run") as run,
        ):
            self.send(request)
            child = self.wait("review")
            self.assertEqual(len(sent), 3)
            item = self.send()["jobs"][0]
            self.assertEqual(
                item["attempts"][0]["summary"]["steps"][0]["error"], "previously_failed"
            )
            self.send(dict(child, action="reject"))
            self.wait("denied")
            self.send(dict(child, action="test"), status=409)
            self.send(request, status=409)
            run.assert_not_called()

    def test_incomplete_receipt_cannot_trigger_revision_even_after_restart(self):
        review = self.start()
        with patch.object(native_tests, "run", return_value={"status": "unconfirmed"}) as run:
            self.send(dict(review, action="test"))
            self.wait("unconfirmed")
            self.refresh()
            self.send(dict(review, proposal=uuid4().hex, action="revise"), status=409)
            self.assertEqual(run.call_count, 1)

    def test_rejection_expiry_revocation_stale_binding_and_untrusted_feedback(self):
        request = self.failed()
        self.send(dict(request, feedback="fake"), status=400)
        self.send(dict(request, binding="b" * 64), status=409)
        self.send(dict(request, proposal=request["id"]), status=409)
        self.send(dict(request, proposal="bad"), status=400)
        with patch.object(self.queue.credentials, "now", return_value=self.who.expires_at):
            self.send(request, status=401)
        self.queue.credentials.revoke(self.grant.credential_id)
        self.send(request, status=401)
        self.grant = self.queue.credentials.issue("demo:operator")
        self.send(dict(action="reject", id=request["id"], binding=request["binding"]))
        self.wait("denied")
        self.send(request, status=409)
        self.assertEqual(len(self.send()["jobs"]), 1)

    def test_restart_revocation_mid_run_and_unknown_outcome_never_retry(self):
        old = self.start()
        request = dict(old, action="revise", proposal=uuid4().hex)
        started, release = Event(), Event()

        def pending(plan, sources):
            started.set()
            release.wait(3)
            return completed(plan, sources, 1)

        with patch.object(native_tests, "run", side_effect=pending) as run:
            try:
                self.send(dict(old, action="test"))
                self.assertTrue(started.wait(2))
                other = LocalJobs(self.queue, [self.path])
                self.assertEqual(other.snapshot(self.who)["jobs"][0]["status"], "interrupted")
                with self.assertRaises(ApprovalError):
                    other.submit(self.who, request)
                self.queue.credentials.revoke(self.grant.credential_id)
            finally:
                release.set()
            self.grant = self.queue.credentials.issue("demo:operator")
            self.wait("unconfirmed")
            self.refresh()
            self.send(request, status=409)
            self.send(dict(old, action="test"), status=409)
            self.assertEqual(run.call_count, 1)

    def test_test_and_model_receipts_must_match_both_snapshots(self):
        request = self.failed()
        from aetheros.workbench import review_cycle

        job = self.service.history()[0][request["id"]]
        modules = linked_jobs.candidate(self.repo, job)
        for key in ("binding", "public_examples", "recover"):
            with self.assertRaises(ApprovalError):
                linked_jobs.candidate(self.repo, dict(job, **{key: False}))
        for key, value in (
            ("outcomes", "f" * 64),
            ("cleaned", False),
            ("source", "0" * 64),
            ("status", "unconfirmed"),
            ("skipped", 1),
            ("total", 0),
            ("exited", False),
        ):
            from copy import deepcopy

            tampered = deepcopy(job)
            tampered["attempts"][0]["after"][key] = value
            with self.subTest(key=key), self.assertRaises(ApprovalError):
                review_cycle.verify(self.service.native, tampered, modules)
        self.assertNotIn("native_feedback", self.send()["jobs"][0])
