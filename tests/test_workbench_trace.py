"""Exercise terminal trace export through ASGI, SQLite and the workbench worker."""

import asyncio
import json
import unittest
from unittest.mock import patch

from aetheros.approvals.web import ApprovalWebApp
from test_approval_web import ORIGIN, exchange
import test_workbench_worker as support


class TraceTests(unittest.TestCase):
    def setUp(self):
        self.job = w = support.WorkerTests()
        self.addCleanup(w.doCleanups)
        w.setUp()
        w.submit()

    def fetch(self, status=200, *, peer=False, method="GET"):
        w = self.job
        app = ApprovalWebApp(w.inbox, origin=ORIGIN, workflows=w.queue)
        actual, headers, raw, _ = asyncio.run(exchange(
            app, path="/api/workflows/" + w.identifier + "/trace",
            token=(w.peer if peer else w.grant).token, method=method,
        ))
        self.assertEqual(actual, status, raw[:160])
        self.assertIn(b"no-store", headers[b"cache-control"])
        self.assertNotIn(w.grant.token.encode(), raw)
        return json.loads(raw)

    def test_only_owner_can_read_finished_workflows_and_export_has_no_raw_identifiers(self):
        w = self.job
        self.fetch(404, peer=True)
        self.fetch(405, method="POST")
        self.fetch(409)
        w.queue.cancel(w.principal, w.identifier)
        w.reach("cancelled")
        report = self.fetch()
        self.assertEqual(report["status"], "cancelled")
        self.assertEqual(report["rounds"], [])
        self.assertEqual(report["dispatches"], 0)
        self.assertNotIn(w.identifier, json.dumps(report))
        self.fetch(404, peer=True)
        w.queue.credentials.revoke(w.grant.credential_id)
        self.fetch(401)

    def test_two_attempts_link_verified_receipts_to_real_permits_across_restart(self):
        w = self.job
        for number in (1, 2):
            w.reach("awaiting_edit")
            w.decide()
            w.reach("awaiting_test")
            w.decide()
            w.development(good=number == 2)
        w.reach("awaiting_delivery")
        w.decide()
        w.reach("published")
        head = w.job()["head"]
        report = self.fetch()
        w.restart()
        self.assertEqual(self.fetch(), report)
        self.assertEqual(w.job()["head"], head)
        self.assertEqual(len(w.backend.calls), 2)
        self.assertEqual(report["status"], "published")
        self.assertEqual(report["dispatches"], 5)
        self.assertEqual(report["receipts"], 5)
        self.assertIsNone(report["billed_cost"])
        first, last = report["rounds"]
        self.assertNotEqual(first["task"], last["task"])
        self.assertNotEqual(first["proposal"]["execution"], last["proposal"]["execution"])
        actions = first["actions"] + last["actions"]
        self.assertEqual([a["kind"] for a in actions], ["edit", "test", "edit", "test", "delivery"])
        self.assertEqual([a["effect_status"] for a in actions],
                         ["succeeded", "failed", "succeeded", "succeeded", "succeeded"])
        self.assertEqual(len({a["receipt"] for a in actions}), 5)
        self.assertEqual(len({a["effect"] for a in actions}), 5)
        self.assertEqual(len({a["worker_session"] for a in actions}), 2)
        for action in actions:
            self.assertEqual(action["decision"], "approved")
            self.assertTrue(action["dispatched"])
            self.assertGreaterEqual(action["review_ms"], 0)
            self.assertGreaterEqual(action["execution_ms"], 0)
        raw = json.dumps(report)
        for value in ("alice", w.identifier, w.job()["ref"], w.job()["draft_commit"],
                      w.job()["request_id"], str(w.root), "solution.py", "config", "diff",
                      *[e["receipt_id"] for e in w.job()["events"] if "receipt_id" in e]):
            self.assertNotIn(value, raw)

    def test_rejected_action_is_reviewed_but_never_dispatched(self):
        w = self.job
        w.reach("awaiting_edit")
        w.decide(False)
        w.reach("denied")
        report = self.fetch()
        self.assertEqual((report["dispatches"], report["receipts"]), (0, 1))
        action, = report["rounds"][0]["actions"]
        self.assertEqual(action["decision"], "denied")
        self.assertFalse(action["dispatched"])
        self.assertIsNone(action["execution_ms"])

    def test_cancel_after_decision_before_scheduling_keeps_receipt(self):
        w = self.job
        w.reach("awaiting_edit")
        w.decide()
        w.queue.cancel(w.principal, w.identifier)
        w.reach("cancelled")
        report = self.fetch()
        self.assertEqual((report["dispatches"], report["receipts"]), (0, 1))
        self.assertEqual(report["rounds"][0]["actions"][0]["decision"], "approved")

    def test_test_result_loss_retains_unknown_without_retry(self):
        w = self.job
        w.reach("awaiting_edit")
        w.decide()
        w.reach("awaiting_test")
        w.decide()
        w.backend.lose_ack = True
        w.reach("unknown")
        report = self.fetch()
        self.assertEqual(report["dispatches"], 2)
        action = report["rounds"][0]["actions"][1]
        self.assertEqual(action["effect_status"], "unknown")
        self.assertEqual(report["status"], "unknown")
        self.assertEqual(len(w.backend.calls), 1)

    def test_damaged_receipt_fails_closed_without_partial_export(self):
        w = self.job
        w.reach("awaiting_edit")
        w.decide(False)
        w.reach("denied")
        w.host.store._connection.execute(
            "UPDATE ledger_events SET payload_json = '{}' WHERE event_type = ?",
            ("approval.authenticated_decision",),
        )
        self.assertNotIn("rounds", self.fetch(409))

    def test_missing_authenticated_decision_cannot_turn_denial_into_no_decision(self):
        w = self.job
        w.reach("awaiting_edit")
        w.decide(False)
        w.reach("denied")
        w.host.store._connection.execute(
            "DELETE FROM ledger_events WHERE event_type = 'approval.authenticated_decision'"
        )
        self.fetch(409)

    def test_missing_effect_suffix_cannot_erase_a_completed_dispatch(self):
        w = self.job
        w.reach("awaiting_edit")
        w.decide()
        w.reach("awaiting_test")
        w.decide()
        w.development(good=True)
        w.reach("awaiting_delivery")
        w.decide()
        w.reach("published")
        self.assertEqual(self.fetch()["dispatches"], 3)
        store = w.host.store
        for stream, in store._connection.execute(
            "SELECT DISTINCT stream_id FROM ledger_events WHERE event_type = 'effect.settled'"
        ).fetchall():
            with self.subTest(effect=stream):
                store._connection.execute("SAVEPOINT truncated")
                try:
                    store._connection.execute(
                        "DELETE FROM ledger_events WHERE stream_id = ? AND sequence > 1", (stream,)
                    )
                    self.fetch(409)
                finally:
                    store._connection.execute("ROLLBACK TO truncated")
                    store._connection.execute("RELEASE truncated")

    def test_guard_is_rechecked_after_projection(self):
        w = self.job
        w.queue.cancel(w.principal, w.identifier)
        w.reach("cancelled")
        original = w.queue._owned

        def revoke(*args):
            owned = original(*args)
            w.queue.credentials.revoke(w.grant.credential_id)
            return owned

        with patch.object(w.queue, "_owned", side_effect=revoke):
            self.fetch(401)
