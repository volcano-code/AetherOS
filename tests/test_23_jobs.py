"""Check two explicit approvals over authenticated HTTP, including restart and revocation."""

import json
from threading import Event
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.workbench import native_partition as part, acceptance
from aetheros.workbench.local_jobs import LocalJobs
from test_23_acceptance import PUBLIC, HELD, run
import test_22_approval as cycle
from test_21_vectors import Encoder


class DeliveryJobs(unittest.TestCase):
    setUp = cycle.SecondReview.setUp
    wait = cycle.SecondReview.wait
    send = cycle.SecondReview.send
    start = cycle.SecondReview.start

    def attach(self):
        p = part.plan_for(str(self.path), self.repo.revision, "tests/test_stock.py", ())
        with patch.object(part, "run", side_effect=lambda p, s, k: run(p, s, k, [0])):
            self.contract = acceptance.calibrate(p, PUBLIC)
        self.pin = acceptance.write(self.contract, self.path.parent / "approved.json")
        self.restart()

    def restart(self, pin=True):
        self.service = self.app.projects = LocalJobs(
            self.queue, [self.path], contracts=[self.pin] if pin else []
        )
        self.service.vectors.encode = Encoder()
        (self.repo,) = self.service.repos.values()

    def operate(self, review, stage, status, failures=()):
        def engine(p, s, ids):
            return run(p, s, ids, [0] if s == p.parent else failures)

        with patch.object(part, "run", side_effect=engine) as worker:
            self.send(dict(review, action=stage))
            self.wait(status)
        expected = PUBLIC if stage == "test" else HELD
        self.assertEqual([c.args[2] for c in worker.call_args_list], [expected, expected])

    def test_public_is_not_independent_even_after_restart(self):
        self.attach()
        menu = self.send()
        self.assertEqual(menu["contracts"][self.repo.key], self.contract.summary())
        self.assertNotIn("failed_indices", json.dumps(menu))
        review = self.start()
        self.send(dict(review, action="accept"), status=409)
        self.operate(review, "test", "passed")
        self.restart(False)
        with patch.object(part, "run") as worker:
            self.send(dict(review, action="accept"), status=409)
            self.assertFalse(worker.called)
        self.restart()
        self.operate(review, "accept", "verified")
        latest = self.send()["jobs"][0]
        self.assertEqual(set(latest["checks"]), {"public", "independent"})
        self.assertNotIn("nodes", json.dumps(latest["checks"]))
        self.assertNotIn("private", json.dumps(latest["checks"]))
        self.send(dict(review, action="accept"), status=409)
        self.send(dict(review, action="test"), status=409)
        self.assertEqual((self.path / "stock.py").read_text(), "uncommitted\n")

    def test_reject_near_miss_without_showing_or_reusing_independent_feedback(self):
        self.attach()
        review = self.start()
        self.operate(review, "test", "passed")
        self.operate(review, "accept", "independent_failed", [3])
        info = self.send()["jobs"][0]["checks"]["independent"]
        self.assertEqual(info["after"]["failed"], 1)
        for name in ("failures", "failed_indices", "private", "nodes", "calls"):
            self.assertNotIn(name, json.dumps(info))
        self.send(dict(review, action="revise", proposal=uuid4().hex), status=409)
        self.send(dict(review, action="accept"), status=409)

    def test_correcting_public_failure_requires_two_new_decisions(self):
        self.attach()
        review = self.start()
        self.operate(review, "test", "failed", [0])
        with cycle.prior.offline([cycle.prior.DIAG, cycle.ALTERNATE]):
            self.send(dict(review, action="revise", proposal=uuid4().hex))
            child = self.wait("review")
        self.assertNotIn("checks", self.send()["jobs"][0])
        self.send(dict(child, action="accept"), status=409)
        self.operate(child, "test", "passed")
        self.operate(child, "accept", "verified")

    def test_revocation_between_runs_and_duplicate_accept(self):
        self.attach()
        review = self.start()
        self.operate(review, "test", "passed")
        started, release = Event(), Event()

        def check(p, s, k):
            started.set()
            release.wait(4)
            return run(p, s, k)

        with patch.object(part, "run", side_effect=check) as worker:
            self.send(dict(review, action="accept"))
            try:
                self.assertTrue(started.wait(3))
                self.send(dict(review, action="accept"), status=409)
                self.queue.credentials.revoke(self.grant.credential_id)
            finally:
                release.set()
            self.grant = self.queue.credentials.issue("demo:operator")
            self.wait("unconfirmed")
            self.assertEqual(worker.call_count, 1)
        self.send(dict(review, action="accept"), status=409)

    def test_previous_repository_tests_have_no_independent_claim(self):
        request = cycle.SecondReview.failed(self)
        row = self.send()["jobs"][0]
        self.assertNotIn("contract", row)
        self.send(dict(action="accept", id=request["id"], binding=request["binding"]), status=409)


class Options(unittest.TestCase):
    import test_workbench_cli as workbench

    setUp = workbench.HostCommands.setUp
    invoke = workbench.HostCommands.invoke

    def test_contract_is_host_only_and_content_pinned(self):
        from scripts import aetheros_workbench as cli
        from contextlib import redirect_stderr
        import io

        pin = "/approved/contract.json::sha256:" + "a" * 64
        for vals in (
            ["--delivery-contract", pin],
            ["--delivery-contract", "bad", "--repository", "root"],
        ):
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                cli.main(["demo", *self.args, *vals])
        with patch.object(cli, "supervise") as server:
            self.invoke("demo", *self.args, "--repository", "root", "--delivery-contract", pin)
            self.assertEqual(server.call_args.kwargs["contracts"], [pin])
