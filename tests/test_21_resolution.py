"""The new UI entry and the command line must run the same locator and guided editor."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

import test_local_projects as projects
import test_nineteen_policy as prior
from test_21_vectors import Encoder
from test_21_native import commit, stats
from aetheros.approvals import ApprovalError
from aetheros.workbench import linked_jobs, native_tests
from aetheros.workbench.local_jobs import LocalJobs


class ResolutionJobs(unittest.TestCase):
    send = projects.LocalProjects.send
    wait = projects.LocalProjects.wait

    def setUp(self):
        projects.LocalProjects.setUp(self)
        self.service.vectors.encode = Encoder()

    def refresh(self):
        self.service = self.app.projects = LocalJobs(self.queue, [self.path])
        self.service.vectors.encode = Encoder()
        (self.repo,) = self.service.repos.values()

    def submit(self, rows=prior.QUANTITY, action="resolve", issue="add_units"):
        body = dict(
            action=action,
            repo=self.repo.key,
            issue=issue,
            id=uuid4().hex,
            examples=json.dumps(rows),
        )
        if action == "resolve":
            body.update(model="q8")
        self.send(body)
        return body

    def test_only_locate_does_not_require_generator_or_save_raw_observations_in_the_list(self):
        self.service.auto_models = []
        with prior.offline([]) as prompts:
            body = self.submit(action="locate")
            self.wait("located")
            self.send(body, status=409)
        job = self.send()["jobs"][0]
        self.assertFalse(prompts)
        self.assertEqual(job["citation"]["symbol"], "add_units")
        self.assertNotIn("examples", job)
        self.assertNotIn("observations", json.dumps(job))
        self.assertEqual(job["attempts"][0]["summary"]["resolution"]["reason"], "observed")
        self.send(dict(action="test", id=body["id"], binding=job["binding"]), status=409)

    def test_static_no_location_and_ambiguous_results_have_distinct_boundaries(self):
        with prior.offline([]) as prompts:
            self.submit([], action="locate")
            self.wait("static_only")
            self.submit([dict(args=[3, 2], actual=99, expected=5)])
            self.wait("invalid")
            self.assertEqual(self.send()["jobs"][0]["attempts"][0]["error"], "not_located")
            (self.path / "stock.py").write_bytes(prior.STOCK["stock.py"])
            (self.path / "duplicate.py").write_bytes(prior.STOCK["stock.py"])
            commit(self.path, "duplicate")
            self.refresh()
            self.submit()
            stopped = self.wait("invalid")
            job = self.send()["jobs"][0]
            summary = job["attempts"][0]["summary"]
            self.assertEqual(summary["decision"]["status"], "ambiguous")
            self.assertEqual(summary["resolution"]["matched"], 2)
            self.assertEqual(
                set(p["path"] for p in summary["resolution"]["candidates"]),
                {"stock.py", "duplicate.py"},
            )
            self.assertFalse(prompts)
            self.send(dict(stopped, action="test"), status=409)
            self.send(dict(stopped, action="reject"))
            self.wait("denied")

    def test_the_same_full_search_drives_review_and_cli_and_approval_checks_native_environment(
        self,
    ):
        from scripts.aetheros_twentyone import evaluate

        replies = [prior.DIAG, dict(expression="current + extra")]
        with prior.offline(replies.copy()) as sent:
            request = self.submit()
            review = self.wait("review")
        job = self.service.history()[0][request["id"]]
        attempt = job["attempts"][0]
        self.assertEqual(job["policy"], "R4-21")
        self.assertEqual(attempt["summary"]["status"], "public_pass")
        with TemporaryDirectory() as tmp, prior.offline(replies.copy()) as second:
            source = Path(tmp) / "ticket.json"
            source.write_text(json.dumps(dict(issue="add_units", examples=prior.QUANTITY)))
            result = evaluate(
                self.repo, source, Path(tmp) / "result.json", vectors=self.service.vectors
            )
        self.assertEqual(sent, second)
        self.assertEqual(result["decision"], attempt["summary"]["decision"])
        self.assertEqual(
            result["resolution"]["candidates"], attempt["summary"]["resolution"]["candidates"]
        )
        self.assertNotIn("observations", json.dumps(result))
        for tampered in (dict(job, resolve=False), dict(job, native_binding="b" * 64)):
            with self.assertRaises(ApprovalError):
                linked_jobs.candidate(self.repo, tampered)
        with patch.object(native_tests, "run", side_effect=[stats(1), stats()]) as run:
            self.refresh()
            self.send(dict(review, action="test"))
            self.wait("passed")
            self.assertEqual(run.call_count, 2)
        self.assertEqual((self.path / "stock.py").read_text(), "uncommitted\n")

    def test_candidate_cannot_switch_dependencies_during_restart(self):
        with prior.offline([prior.DIAG, dict(expression="current + extra")]):
            self.submit()
            review = self.wait("review")
        self.refresh()
        with (
            patch.object(native_tests, "environment", return_value="a" * 64),
            patch.object(native_tests, "run") as run,
        ):
            self.send(dict(review, action="test"), status=409)
            self.assertFalse(run.called)

    def test_no_tests_never_becomes_a_verified_fix(self):
        (self.path / "stock.py").write_bytes(prior.STOCK["stock.py"])
        (self.path / "tests/test_stock.py").unlink()
        commit(self.path, "remove tests")
        self.refresh()
        with prior.offline([prior.DIAG, dict(expression="current + extra")]):
            self.submit()
            review = self.wait("review")
        shown = self.send()["jobs"][0]
        self.assertEqual(shown["test_problem"], "no_tests")
        self.send(dict(review, action="test"), status=409)
        self.assertEqual(shown["attempts"][0]["summary"]["status"], "public_pass")

    def test_encoder_error_is_not_reported_as_a_test_failure_or_absent_function(self):
        for error, reason in [
            (FileNotFoundError(), "encoder_missing"),
            (TimeoutError(), "encoder_timeout"),
            (ValueError("not to be sent"), "index_invalid"),
        ]:
            with (
                prior.offline([]) as prompts,
                patch.object(self.service.vectors, "encode", side_effect=error),
            ):
                self.submit()
                self.wait(reason)
                self.assertFalse(prompts)
                self.assertNotIn("not to be sent", json.dumps(self.send()))
