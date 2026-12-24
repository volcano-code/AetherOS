"""The interactive Git path uses actual local Git objects, a real ledger and no inference in CI."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.approvals import ApprovalError
from aetheros.approvals.cli import open_credentials
from aetheros.approvals.web import ApprovalWebApp
from aetheros.workbench import local_execution as engine
from aetheros.workbench.local_jobs import LocalJobs
from aetheros.workbench.local_repository import Repository, git
from aetheros.workbench.queue import WorkQueue
from test_approval_web import exchange, ORIGIN


def fixture(path):
    git(path, "init", "-q", "--template=")
    (path/"tests").mkdir()
    (path/"stock.py").write_text("def add_units(current, extra):\n    return current - extra\n")
    (path/"tests/test_stock.py").write_text("from stock import add_units\n\ndef test_units():\n    assert add_units(3, 2) == 5\n")
    (path/"secrets.py").write_text("def private():\n    return 'secret'\n")
    (path/"linked.py").symlink_to("stock.py")
    (path/"readme.txt").write_text("unrelated")
    git(path, "add", ".")
    git(path, "-c", "user.name=fixture", "-c", "user.email=example@example.invalid", "commit", "-qm", "base")
    (path/"stock.py").write_text("uncommitted\n")


def proposal(new="return current + extra"):
    return dict(turn=dict(sha256="b"*64, usage=dict(total_tokens=17), elapsed_ms=13),
                proofs=[[{}, {}]], edits=[dict(at="2", new=new)], error=None)


def result(failed=0, suite="same"):
    return dict(run=uuid4().hex, failed=failed, total=2, skipped=0, suite=suite,
                detail="AssertionError" if failed else "")


class LocalProjects(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = root/"checkout"
        self.path.mkdir()
        fixture(self.path)
        data = root/"state"
        data.mkdir(mode=0o700)
        store, credentials = open_credentials(data)
        self.enterContext(store)
        self.grant = credentials.issue("demo:operator")
        self.who = credentials.authenticate(self.grant.token)
        self.queue = WorkQueue(credentials)
        self.enterContext(patch.object(engine, "models", return_value=[dict(id="q8", ready=True),
                                                                       dict(id="r32", ready=False)]))
        self.service = LocalJobs(self.queue, [self.path])
        self.repo, = self.service.repos.values()
        self.app = ApprovalWebApp(SimpleNamespace(credentials=credentials), workflows=self.queue,
                                  origin=ORIGIN, projects=self.service)
        self.inquiry = dict(action="search", repo=self.repo.key, issue="fix add_units")

    def send(self, body=None, *, token="", status=200, app=None, headers=(), suffix=""):
        code, _, raw, _ = asyncio.run(exchange(
            app or self.app, path="/api/projects"+suffix, token=self.grant.token if token == "" else token,
            method="GET" if body is None else "POST", headers=headers,
            body=b"" if body is None else json.dumps(body).encode()))
        self.assertEqual(code, status, raw[:160])
        self.assertNotIn(self.grant.token.encode(), raw)
        self.assertNotIn(str(self.path).encode(), raw)
        return json.loads(raw)

    def generate(self):
        hit, = self.send(self.inquiry)["hits"]
        return dict(self.inquiry, action="generate", choice=hit["choice"], model="q8", id=uuid4().hex)

    def wait(self, expected):
        deadline = monotonic()+3
        while self.service.active is not None:
            if monotonic() > deadline:
                self.fail("worker still active")
            sleep(.01)
        j = self.send()["jobs"][0]
        self.assertEqual(j["status"], expected)
        return dict(id=j["id"], binding=j["binding"])

    def test_pinned_commits_only_and_unchanged_checkout(self):
        self.assertEqual(set(self.repo.files), {"stock.py", "tests/test_stock.py"})
        self.assertEqual(self.repo.describe()["framework"], "pytest")
        self.assertEqual(self.repo.key, Repository.open(str(self.path)+"::"+self.repo.revision).key)
        with self.assertRaises(ValueError):
            Repository.open(str(self.path)+"::HEAD")
        self.assertEqual(self.repo.search("zzzz"), [])
        hit, = self.send(self.inquiry)["hits"]
        self.assertIn("current - extra", hit["code"])
        self.assertNotIn("uncommitted", hit["code"])
        _, diff = engine.render(self.repo, self.repo.search("add_units")[0], proposal()["edits"])
        self.assertTrue(diff.startswith("--- a/stock.py\n+++ b/stock.py\n"))
        self.assertEqual((self.path/"stock.py").read_text(), "uncommitted\n")

    def test_disabled_unauthorized_cross_origin_and_revocation(self):
        other = self.queue.credentials.issue("demo:other")
        self.send(token=None, status=401)
        self.send(token=other.token, status=403)
        self.send(self.inquiry, headers=[(b"origin", None), (b"origin", b"https://other.test")], status=403)
        blank = ApprovalWebApp(self.app.inbox, workflows=self.queue, origin=ORIGIN)
        self.assertFalse(self.send(app=blank)["enabled"])
        self.send(self.inquiry, app=blank, status=403)
        self.queue.credentials.revoke(self.grant.credential_id)
        self.send(status=401)

    def test_closed_inputs_and_changed_issue_rejected(self):
        req = self.generate()
        for changed in [dict(path="/tmp"), dict(command="anything"), dict(model="r32"), dict(model="cloud"),
                        dict(repo="bad"), dict(issue="different add_units"), dict(choice="0"),
                        dict(id="bad"), dict(issue="a"*1201), dict(issue="\ud800")]:
            self.send(dict(req, **changed), status=400)
        self.assertFalse(self.send()["jobs"])

    def test_restart_stale_binding_and_one_shot_test(self):
        req = self.generate()
        with patch.object(engine, "propose", return_value=proposal()) as gen, patch.object(
                engine, "run_tests", side_effect=[result(1), result()]) as run:
            self.send(req)
            review = self.wait("review")
            self.send(req, status=409)
            gen.assert_called_once()
            self.assertFalse(run.called)
            self.app.projects = self.service = LocalJobs(self.queue, [self.path])
            self.assertEqual(review, self.wait("review"))
            self.send(dict(review, action="test", binding="changed"), status=409)
            self.assertFalse(run.called)
            self.send(dict(review, action="test"))
            self.wait("passed")
            self.send(dict(review, action="test"), status=409)
            self.assertEqual(run.call_count, 2)
            self.assertNotIn("turn", self.send()["jobs"][0]["attempts"][0])
            self.assertEqual((self.path/"stock.py").read_text(), "uncommitted\n")

    def test_review_decline_never_runs_tests(self):
        with patch.object(engine, "propose", return_value=proposal()), patch.object(engine, "run_tests") as run:
            self.send(self.generate())
            review = self.wait("review")
            self.send(dict(review, action="reject"))
            self.wait("denied")
            self.send(dict(review, action="test"), status=409)
            run.assert_not_called()

    def test_executed_feedback_is_bounded_and_reapproval_required(self):
        with patch.object(engine, "propose", side_effect=[proposal("return current"), proposal()]) as gen, \
                patch.object(engine, "run_tests", side_effect=[result(1), result(1), result(1), result()]) as run:
            self.send(self.generate())
            old = self.wait("review")
            self.send(dict(old, action="test"))
            self.send(dict(self.wait("failed"), action="correct"))
            new = self.wait("review")
            self.assertEqual(gen.call_args.args[1]["feedback"]["test"], "AssertionError")
            self.assertNotEqual(old["binding"], new["binding"])
            self.assertEqual(run.call_count, 2)
            self.send(dict(old, action="test"), status=409)
            self.send(dict(new, action="test"))
            self.wait("passed")
            self.send(dict(new, action="correct"), status=409)

    def test_invalid_edits_never_execute_or_get_a_third_call(self):
        with patch.object(engine, "propose", side_effect=lambda *_: proposal("return missing")) as gen, \
                patch.object(engine, "run_tests") as run:
            self.send(self.generate())
            self.send(dict(self.wait("invalid"), action="correct"))
            self.send(dict(self.wait("invalid"), action="correct"), status=409)
            self.assertEqual(gen.call_count, 2)
            run.assert_not_called()

    def test_concurrent_duplicate_has_one_reservation(self):
        gate = Event()

        def dispatch(*args):
            gate.wait(3)
            return proposal()

        req = self.generate()

        def attempt(_):
            try:
                self.service.submit(self.who, req)
                return "started"
            except ApprovalError:
                return "blocked"

        with patch.object(engine, "propose", side_effect=dispatch) as gen, ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(attempt, range(2)))
            gate.set()
            self.wait("review")
            self.assertCountEqual(outcomes, ["blocked", "started"])
            gen.assert_called_once()

    def test_passing_parent_or_different_collection_is_not_a_repair(self):
        with patch.object(engine, "propose", side_effect=lambda *_: proposal()), patch.object(
                engine, "run_tests", side_effect=[result(), result(), result(1), result(suite="other")]):
            for outcome in ("unreproduced", "inconclusive"):
                self.send(self.generate())
                self.send(dict(self.wait("review"), action="test"))
                self.wait(outcome)

    def test_hidden_repository_and_missing_model_leave_search_available(self):
        with patch.object(engine, "models", return_value=[dict(id="q8", ready=False)]):
            self.app.projects = self.service = LocalJobs(self.queue, [self.path])
        self.send(self.generate(), status=400)
        self.assertFalse(self.send()["jobs"])
        self.send(dict(self.inquiry, repo="not-registered"), status=400)

    def test_unconfirmed_result_cannot_be_retried_or_approved(self):
        req = self.generate()
        with patch.object(engine, "propose", side_effect=RuntimeError("sensitive trace")) as gen:
            self.send(req)
            deadline = monotonic()+3
            while self.service.active is not None and monotonic()<deadline:
                sleep(.01)
            row = self.send()["jobs"][0]
            self.assertEqual(row["status"], "unconfirmed")
            self.assertNotIn("sensitive trace", str(row))
            self.send(req, status=409)
            self.send(dict(action="test", id=req["id"], binding="missing"), status=409)
            gen.assert_called_once()
