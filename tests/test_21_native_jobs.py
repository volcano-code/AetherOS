"""Operator approval and durable execution of a reference comparison via /api/projects."""

from threading import Event
import unittest
from unittest.mock import patch
from uuid import uuid4

import test_local_projects as projects
from test_21_native import commit, stats
from aetheros.workbench import native_tests
from aetheros.workbench.local_jobs import LocalJobs


class NativeJobs(unittest.TestCase):
    send = projects.LocalProjects.send
    wait = projects.LocalProjects.wait

    def setUp(self):
        projects.LocalProjects.setUp(self)
        self.parent = self.repo
        (self.path / "stock.py").write_text(
            "def add_units(current, extra):\n    return current + extra\n"
        )
        fixed = commit(self.path, "correct count")
        (self.path / "stock.py").write_text("uncommitted\n")
        self.specs = [str(self.path) + "::" + v for v in (self.parent.revision, fixed)]
        self.restart()
        self.reference = list(self.service.repos)[1]
        self.intent = dict(
            repo=self.parent.key, reference=self.reference, suite="tests/test_stock.py"
        )

    def restart(self):
        self.app.projects = self.service = LocalJobs(self.queue, self.specs)

    def plan(self, **changes):
        intent = {**self.intent, **changes}
        draft = self.send(dict(intent, action="plan_tests"))
        self.assertEqual(draft["suite"], intent["suite"])
        self.assertEqual(draft["image"], native_tests.PYTEST_IMAGE)
        self.assertNotIn("uncommitted", str(draft))
        return dict(intent, action="reproduce", id=uuid4().hex, binding=draft["binding"])

    def test_preview_cannot_execute_stale_approval_or_apply_reference_code(self):
        with patch.object(native_tests, "run", side_effect=[stats(1), stats()]) as run:
            self.assertIn("native", self.send())
            job = self.plan()
            self.send(dict(job, binding="a" * 64), status=409)
            self.send(dict(job, suite="tests"), status=409)
            self.send(dict(job, suite="../stock.py"), status=400)
            self.send(dict(job, repo=self.reference), status=409)
            self.send(dict(job, extra="bad"), status=400)
            self.send(job, token="invalid", status=401)
            self.assertFalse(run.called)
            self.send(job)
            self.wait("reproduced")
            self.restart()
            self.wait("reproduced")
            self.send(job, status=409)
            self.assertEqual(run.call_count, 2)
            earlier, later = [x.args[1] for x in run.call_args_list]
            self.assertIn(b"current - extra", earlier["stock.py"])
            self.assertIn(b"current + extra", later["stock.py"])
            self.assertEqual((self.path / "stock.py").read_text(), "uncommitted\n")
            saved = self.send()["jobs"][0]
            self.assertEqual(saved["reference"], self.reference)
            self.assertEqual(saved["attempts"][0]["before"]["failed"], 1)
            self.assertEqual(saved["attempts"][0]["after"]["failed"], 0)
            self.assertTrue(saved["native"])
            self.assertNotIn("passed", saved["status"])

    def test_only_current_commit_requested_means_one_run_and_no_claim_of_fix(self):
        for n, status in ((1, "baseline_failed"), (0, "unreproduced")):
            with patch.object(native_tests, "run", side_effect=[stats(n)]) as run:
                self.send(self.plan(reference=self.parent.key))
                self.wait(status)
                self.assertEqual(run.call_count, 1)

    def test_infrastructure_failure_does_not_launch_a_second_job(self):
        for reason in (
            "dependency_missing",
            "timed_out",
            "unconfirmed",
            "missing_data",
            "collection_error",
        ):
            with patch.object(native_tests, "run", side_effect=[dict(status=reason)]) as run:
                body = self.plan()
                self.send(body)
                self.wait(reason)
                self.assertEqual(run.call_count, 1)
                self.restart()
                self.send(body, status=409)
                self.assertEqual(run.call_count, 1)
                self.assertNotIn("after", self.send()["jobs"][0]["attempts"][0])

    def test_parallel_submit_restart_and_revocation_never_replay_pending_execution(self):
        first, release = Event(), Event()

        def execute(plan, source):
            first.set()
            release.wait(4)
            return stats(1)

        with patch.object(native_tests, "run", side_effect=execute) as run:
            body = self.plan()
            try:
                self.send(body)
                self.assertTrue(first.wait(2))
                self.send(body, status=409)
                other = LocalJobs(self.queue, self.specs)
                self.assertEqual(other.snapshot(self.who)["jobs"][0]["status"], "interrupted")
                self.queue.credentials.revoke(self.grant.credential_id)
            finally:
                release.set()
            self.grant = self.queue.credentials.issue("demo:operator")
            self.wait("unconfirmed")
            self.assertEqual(run.call_count, 1)
            self.assertNotIn("after", self.send()["jobs"][0]["attempts"][0])
            self.send(body, status=409)
