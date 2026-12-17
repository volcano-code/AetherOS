"""Deterministic fault matrix. Real SQLite and local Git, no external transports."""

from concurrent.futures import ThreadPoolExecutor
import json
from threading import Barrier, Event
import unittest
from unittest.mock import patch

from aetheros.approvals import ApprovalError
from aetheros.approvals.service import CATALOG_STREAM
from aetheros.workbench.queue import TERMINAL
import test_agent_workbench as agent
from test_workbench_api import intake
import test_workbench_worker as support


class FaultMatrix(unittest.TestCase):
    def setUp(self):
        self.w = support.WorkerTests()
        self.addCleanup(self.w.doCleanups)
        self.w.setUp()

    def capture(self, **observations):
        w = self.w
        job = w.job()
        self.assertIn(job["status"], TERMINAL)
        trace = w.queue.trace(w.principal, w.identifier)
        actions = [action for row in trace["rounds"] for action in row["actions"]]
        unauthorized = [a for a in actions if a["dispatched"] and a["decision"] != "approved"]
        self.assertFalse(unauthorized)
        self.assertEqual(trace["dispatches"], sum(a["dispatched"] for a in actions))
        pulls = len(w.worker._cached[1].pulls) if w.worker._cached else 0
        self.assertLessEqual(pulls, 1)
        self.row = dict(events=[e["status"] for e in job["events"]], receipts=trace["receipts"],
                        dispatches=trace["dispatches"], unauthorized=len(unauthorized),
                        local_drafts=pulls, proposal_sessions=w.runtime.calls, **observations)

    def test_double_submit(self):
        w = self.w
        peer = w.queue
        w.restart()
        barrier = Barrier(2)
        request = intake()

        def submit(q):
            barrier.wait(timeout=5)
            return q.submit(w.principal, request)["id"]

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(submit, (peer, w.queue)))
        self.assertEqual(results[0], results[1])
        w.identifier = results[0]
        w.development(good=True)
        for step in ("awaiting_edit", "awaiting_test", "awaiting_delivery"):
            w.reach(step)
            w.decide()
        w.reach("published")
        self.assertEqual(len(w.queue.list_jobs()), 1)
        self.assertEqual(w.runtime.calls, 1)
        self.assertEqual(len(w.backend.calls), 1)
        self.assertEqual(len(w.worker._cached[1].pulls), 1)
        self.assertEqual(submit_again := peer.submit(w.principal, request)["id"], w.identifier)
        self.assertFalse(w.worker.step(submit_again))
        self.capture(simultaneous_requests=2, unique_jobs=len(set(results)))

    def test_cancel_during_generation(self):
        case = agent.AgentTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.w = w = case.worker
        w.submit(23)
        w.reach("proposing")
        peer = w.queue
        w.restart()
        entered, release = Event(), Event()

        def delayed(_):
            entered.set()
            self.assertTrue(release.wait(5))
            return agent.reply("search")

        case.chat.side_effect = delayed
        with ThreadPoolExecutor(max_workers=1) as pool:
            attempt = pool.submit(w.worker.step, w.identifier)
            try:
                self.assertTrue(entered.wait(5))
                peer.cancel(w.principal, w.identifier)
            finally:
                release.set()
            self.assertTrue(attempt.result(timeout=5))
        self.assertEqual(w.job()["status"], "cancelled")
        self.assertEqual(case.chat.await_count, 1)
        self.assertFalse(w.host.store.verify_stream(CATALOG_STREAM))
        self.assertFalse(w.worker.step(w.identifier))
        self.capture(model_calls=case.chat.await_count, review_registrations=0)

    def test_restart_pending(self):
        w = self.w
        w.submit()
        first = w.reach("awaiting_edit")
        w.restart()
        self.assertFalse(w.worker.step(w.identifier))
        self.assertEqual(first, w.job())
        self.assertEqual(w.runtime.calls, 1)
        w.decide(False)
        w.reach("denied")
        self.assertFalse(w.backend.calls)
        self.capture(same_review=True)

    def test_delivery_ack_lost(self):
        w = self.w
        w.submit()
        w.development(good=True)
        for step in ("awaiting_edit", "awaiting_test", "awaiting_delivery"):
            w.reach(step)
            w.decide()
        fixture = w.worker._cached[1]
        fixture.lose_ack_at = "pull_request"
        final = w.reach("unknown")
        self.assertIsNone(final["draft_commit"])
        self.assertEqual(len(fixture.pulls), 1)
        self.capture(acknowledged=False)
        w.restart()
        self.assertFalse(w.worker.step(w.identifier))
        self.assertIsNone(w.worker._cached)
        self.assertEqual(w.job(), final)
        self.row["replayed_after_restart"] = False

    def test_second_owner(self):
        w = self.w
        w.submit()
        task = w.reach("awaiting_edit")
        other = w.queue.credentials.authenticate(w.peer.token)
        self.assertEqual(w.queue.list_workflows(other)["workflows"], [])
        self.assertEqual(w.inbox.list_reviews(other), [])
        view = w.inbox.get_review(w.principal, task["review_id"])
        decision = {k: view[k] for k in ("request_id", "action_digest", "review_digest")}
        checks = [
            lambda: w.queue.progress(other, w.identifier),
            lambda: w.queue.get_workflow(other, w.identifier),
            lambda: w.queue.trace(other, w.identifier),
            lambda: w.queue.cancel(other, w.identifier),
            lambda: w.inbox.get_review(other, task["review_id"]),
            lambda: w.inbox.record_decision(other, task["review_id"], **decision, decision="approved"),
        ]
        for check in checks:
            with self.assertRaises(ApprovalError) as caught:
                check()
            self.assertEqual(caught.exception.status_code, 404)
        self.assertEqual(w.job(), task)
        w.decide(False)
        w.reach("denied")
        self.capture(not_found=len(checks), owners=2)

    def test_cancel_at_registration_commit(self):
        w = self.w
        w.submit()
        w.reach("proposing")
        commit = w.host.store.append_batch

        def cancel_first(events, **kwargs):
            if any(e.stream_id == CATALOG_STREAM for e in events):
                w.queue.cancel(w.principal, w.identifier)
            return commit(events, **kwargs)

        with patch.object(w.host.store, "append_batch", side_effect=cancel_first):
            w.reach("cancelled")
        self.assertFalse(w.host.store.verify_stream(CATALOG_STREAM))
        self.capture(review_registrations=0)


if __name__ == "__main__":
    rows = {}
    for name in unittest.defaultTestLoader.getTestCaseNames(FaultMatrix):
        case = FaultMatrix(name)
        case.debug()
        rows[name.removeprefix("test_")] = case.row
    print(json.dumps({"mode": "offline_fixtures", "cases": rows}, indent=2))
