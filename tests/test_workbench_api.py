"""Exercise the loopback workbench contract with real credentials and SQLite."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.approvals.credentials import ApprovalCredentials
from aetheros.approvals.web import ApprovalWebApp
from aetheros.delivery import DeliveryArtifactStore
from aetheros.evaluation import DEVELOPMENT_CODES, TASKS
from aetheros.ledger import ConcurrentAppendError, SQLiteEventStore
from test_approval_web import exchange, ORIGIN


def intake(number=13):
    return {"request_id": str(uuid4()), "repository": "fixture/issue-export",
            "issue_number": number}


class WorkbenchTests(unittest.TestCase):
    def host(self):
        from aetheros.workbench.queue import WorkQueue

        store = self.enterContext(SQLiteEventStore(self.root / "ledger"))
        credentials = ApprovalCredentials(
            store, DeliveryArtifactStore(self.root / "credentials"), clock=lambda: self.now,
        )
        return WorkQueue(credentials)

    def setUp(self):
        self.now = datetime(2026, 12, 12, tzinfo=timezone.utc)
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.queue = self.host()
        self.peer = self.host()
        self.alice = self.queue.credentials.issue("owner:alice")
        self.bob = self.queue.credentials.issue("owner:bob")
        self.principal = self.queue.credentials.authenticate(self.alice.token)
        self.inbox = SimpleNamespace(credentials=self.queue.credentials)
        self.app = ApprovalWebApp(self.inbox, origin=ORIGIN, workflows=self.queue)

    def send(self, path="", body=None, *, expected=200, grant=None, **kwargs):
        data = b"" if body is None else body if isinstance(body, bytes) else json.dumps(body).encode()
        status, headers, raw, _ = asyncio.run(exchange(
            self.app, path="/api/workflows" + path,
            token=kwargs.pop("token", (grant or self.alice).token), method="POST" if data else "GET",
            body=data, **kwargs,
        ))
        self.assertEqual(status, expected, raw[:200])
        self.assertIn(b"no-store", headers[b"cache-control"])
        self.assertNotIn(self.alice.token.encode(), raw)
        return json.loads(raw)

    def test_authentication_is_mandatory_and_default_approval_app_has_no_task_routes(self):
        self.send(token=None, expected=401)
        self.send(body=intake(), token=None, expected=401)
        self.assertEqual(self.queue.list_jobs(), [])
        self.app = ApprovalWebApp(self.inbox, origin=ORIGIN)
        self.send(expected=404)
        self.send(body=intake(), expected=404)
        self.assertEqual(self.queue.list_jobs(), [])

    def test_workbench_shell_is_opt_in_and_keeps_the_approval_security_headers(self):
        default = ApprovalWebApp(self.inbox, origin=ORIGIN)
        for path, mime in (("/", b"text/html"), ("/workbench.js", b"text/javascript"),
                           ("/workbench.css", b"text/css")):
            status, headers, raw, _ = asyncio.run(exchange(self.app, path=path, token=None))
            self.assertEqual(status, 200)
            self.assertIn(mime, headers[b"content-type"])
            self.assertIn(b"default-src 'none'", headers[b"content-security-policy"])
            self.assertIn(b"no-store", headers[b"cache-control"])
            self.assertNotIn(self.alice.token.encode(), raw)
            if path == "/":
                self.assertIn(b"/workbench.js", raw)
                self.assertIn(b"/workbench.css", raw)
            else:
                self.assertEqual(asyncio.run(exchange(default, path=path, token=None))[0], 404)

    def test_issue_numbers_bind_only_the_ten_public_development_tasks_across_restarts(self):
        expected = ["config", "pagination", "timezone", "csv", "labels", "billing",
                    "reopens", "query", "workload", "blockers"]
        self.assertEqual(set(expected), set(TASKS))
        issues = self.send()["issues"]
        self.assertEqual([(i["issue_number"], i["case_id"]) for i in issues],
                         list(enumerate(expected, 13)))
        for item in issues:
            self.assertEqual(set(item), {"issue_number", "case_id", "repository", "title", "description"})
            self.assertEqual(item["repository"], TASKS[item["case_id"]].manifest()["repository"])
            for key in ("title", "description"):
                self.assertRegex(item[key], "[一-鿿]")
            detail = self.send(body=intake(item["issue_number"]))
            self.assertEqual({key: detail[key] for key in item}, item)
        self.assertEqual([j["case_id"] for j in self.host().list_jobs()], expected)
        for number in (12, 23):
            self.send(body=intake(number), expected=400)

    def test_feedback_codes_have_chinese_labels(self):
        _, _, raw, _ = asyncio.run(exchange(self.app, path="/workbench.js", token=None))
        labels = set(re.findall(r'\b([a-z_]+):\s*"[^"]*[一-鿿]', raw.decode()))
        self.assertFalse(DEVELOPMENT_CODES - labels)

    def test_no_side_effect_at_intake_and_only_admitted_issues_are_selectable(self):
        catalog = self.send()
        self.assertEqual(catalog["workflows"], [])
        request = intake()
        detail = self.send(body=request)
        self.assertEqual(detail["case_id"], "config")
        self.assertEqual((detail["status"], detail["round"]), ("queued", 0))
        self.assertIsNone(detail["review_id"])
        self.assertEqual(detail["rounds"], [])
        self.assertFalse(detail["cancel_requested"])
        self.assertEqual(self.send("/" + detail["id"]), detail)
        self.assertEqual(self.send("/" + detail["id"] + "/events"), {"events": detail["events"]})
        self.assertEqual([e["status"] for e in detail["events"]], ["queued"])
        self.assertEqual(self.send(body=request), detail)
        self.assertEqual(len(self.peer.list_jobs()), 1)
        job = self.peer.read(detail["id"])
        self.assertEqual((job["owner_id"], job["request_id"]), ("owner:alice", request["request_id"]))
        for internal in ("request_id", "owner_id", "ref", "head"):
            self.assertNotIn(internal, detail)
        self.assertNotIn(request["request_id"], json.dumps(self.send()))
        self.send(body={**request, "issue_number": 14}, expected=409)
        second = self.send(body=intake(15))
        self.assertEqual([row["id"] for row in self.send()["workflows"]],
                         [second["id"], detail["id"]])

    def test_same_key_is_scoped_to_owner_and_unknown_is_indistinguishable(self):
        request = intake()
        first = self.send(body=request)
        self.assertEqual(self.send(grant=self.bob)["workflows"], [])
        other = self.send(body=request, grant=self.bob)
        self.assertNotEqual(first["id"], other["id"])
        for suffix in ("", "/events", "/cancel"):
            body = {} if suffix == "/cancel" else None
            missing = self.send("/" + str(uuid4()) + suffix, body, expected=404)
            self.assertEqual(self.send("/" + other["id"] + suffix, body, expected=404), missing)
        self.assertFalse(self.peer.read(other["id"])["cancel_requested"])

    def test_strict_protocol_rejects_client_authority_and_bad_framing(self):
        request = intake()
        for key in ("owner_id", "command", "url", "path", "case_id", "budget", "runtime", "id"):
            self.send(body={**request, key: "injected"}, expected=400)
        for key, value in (("issue_number", True), ("issue_number", 13.0), ("issue_number", 999),
                           ("repository", "other/repo"), ("request_id", "not-canonical"),
                           ("request_id", "AFEAB275-3481-4B84-B2C2-ADF582108D99"), ("request_id", [])):
            self.send(body={**request, key: value}, expected=400)
        for body in (b"[]", b"null", b"{}", b'{"issue_number": NaN}', b"\xff",
                     (json.dumps(request)[:-1] + ', "issue_number": 14}').encode()):
            self.send(body=body, expected=400)
        self.send(body=b"x" * 4097, expected=413)
        self.send(body=request, headers=[(b"origin", None)], expected=403)
        self.send(body=request, headers=[(b"origin", None), (b"origin", b"https://x.test")],
                  expected=403)
        self.send(query=b"token=bad", expected=400)
        self.send("/" + str(uuid4()) + "/execute", body={}, expected=404)
        self.send("/" + str(uuid4()) + "/events", body={}, expected=405)
        self.send("/" + str(uuid4()) + "/cancel", expected=405)
        self.assertEqual(self.queue.list_jobs(), [])

    def test_concurrent_submission_replays_the_same_result_under_a_fresh_connection(self):
        body = intake()
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = list(pool.map(lambda q: q.submit(self.principal, body), (self.queue, self.peer)))
        self.assertEqual(jobs[0], jobs[1])
        self.assertEqual(len(self.host().list_jobs()), 1)

    def test_expiry_while_waiting_for_commit_rolls_back_intake(self):
        commit = self.queue.store.append_batch

        def after_expiry(*args, **kwargs):
            self.now = self.alice.expires_at
            return commit(*args, **kwargs)

        with patch.object(self.queue.store, "append_batch", side_effect=after_expiry):
            self.send(body=intake(), expected=401)
        self.assertEqual(self.peer.list_jobs(), [])

    def test_revocation_between_guard_and_commit_cannot_queue_work(self):
        commit = self.queue.store.append_batch

        def revoked(*args, **kwargs):
            self.peer.credentials.revoke(self.alice.credential_id)
            return commit(*args, **kwargs)

        with patch.object(self.queue.store, "append_batch", side_effect=revoked):
            self.send(body=intake(), expected=401)
        self.assertEqual(self.peer.list_jobs(), [])

    def test_revocation_during_projection_withholds_workflow_responses(self):
        request = intake()
        path = "/" + self.send(body=request)["id"]
        project = self.queue._project
        for target, body in (("", None), (path, None), (path + "/events", None),
                             ("", request), ("", intake()), (path + "/cancel", {})):
            with self.subTest(target=target, body=body):
                grant = self.queue.credentials.issue("owner:alice")

                def revoke(entry):
                    self.peer.credentials.revoke(grant.credential_id)
                    return project(entry)

                with patch.object(self.queue, "_project", side_effect=revoke):
                    result = self.send(target, body, grant=grant, expected=401)
                self.assertEqual(result, {"error": {"code": "unauthorized"}})

        # A committed submission survives revocation. Cancellation was pre-commit.
        self.assertEqual(len(self.peer.list_jobs()), 2)
        self.assertFalse(self.send(path)["cancel_requested"])

    def test_revocation_after_cancel_commit_withholds_first_and_replayed_response(self):
        path = "/" + self.send(body=intake())["id"]
        project = self.queue._project
        for attempt in range(2):
            with self.subTest(attempt=attempt):
                grant = self.queue.credentials.issue("owner:alice")

                def revoke_after_commit(entry):
                    job = project(entry)
                    if job["cancel_requested"]:
                        self.peer.credentials.revoke(grant.credential_id)
                    return job

                with patch.object(self.queue, "_project", side_effect=revoke_after_commit):
                    self.send(path + "/cancel", {}, grant=grant, expected=401)
        self.assertEqual([e["status"] for e in self.send(path)["events"]],
                         ["queued", "cancel_requested"])

    def test_event_cursor_is_bounded_and_zero_execution_during_review(self):
        detail = self.send(body=intake())
        path = "/" + detail["id"]
        queued = self.peer.read(detail["id"])
        job = self.peer.advance(queued, "proposing", round=1)
        review_id, ref = str(uuid4()), str(uuid4())
        job = self.peer.advance(job, "awaiting_edit", review_id=review_id, ref=ref,
                                rounds=[{"round": 1, "proposal_status": "accepted"}])
        before = self.send(path)
        self.assertEqual(before["review_id"], review_id)
        self.assertEqual(before["rounds"][0]["proposal_status"], "accepted")
        self.assertNotIn(ref, json.dumps(before))
        self.assertEqual([r["status"] for r in before["events"]],
                         ["queued", "proposing", "awaiting_edit"])
        cursor = self.send(path + "/events", headers=[(b"x-events-after", b"1")])
        self.assertEqual(cursor, {"events": before["events"][1:]})
        self.send(path + "/events", headers=[(b"x-events-after", b"-1")], expected=400)
        self.assertEqual(self.peer.read(detail["id"])["head"], job["head"])
        self.assertIsNone(self.peer.advance(job, "editing")["review_id"])

    def test_cancel_is_intent_and_blocks_stale_claim_and_fresh_dispatch(self):
        created = self.send(body=intake())
        target = "/" + created["id"] + "/cancel"
        stale = self.peer.read(created["id"])
        self.send(target, {"force": True}, expected=400)
        cancelled = self.send(target, {})
        self.assertEqual(cancelled["status"], "queued")
        self.assertTrue(cancelled["cancel_requested"])
        self.assertEqual(self.send(target, {}), cancelled)
        with self.assertRaises(ConcurrentAppendError):
            self.peer.advance(stale, "proposing")
        current = self.peer.read(created["id"])
        with self.assertRaises(ValueError):
            self.peer.advance(current, "proposing")
        closed = self.peer.advance(current, "cancelled")
        self.assertEqual(self.send("/" + created["id"])["status"], "cancelled")
        with self.assertRaises(ValueError):
            self.peer.advance(closed, "proposing")
        self.assertTrue(self.send(target, {})["cancel_requested"])

    def test_cancel_preserves_unconfirmed_action_and_terminal_state(self):
        created = self.send(body=intake())
        job = self.peer.advance(self.peer.read(created["id"]), "proposing")
        target = "/" + job["id"] + "/cancel"
        self.send(target, {})
        self.peer.advance(self.peer.read(job["id"]), "unknown", reason="outcome_unconfirmed")
        self.assertEqual(self.send(target, {})["status"], "unknown")
        self.assertEqual(self.send("/" + job["id"])["reason"], "outcome_unconfirmed")

    def test_host_cannot_change_identity_or_expose_a_log_in_progress(self):
        detail = self.send(body=intake())
        job = self.peer.read(detail["id"])
        for bad in ({"reason": "/tmp/PRIVATE/credential"}, {"ref": "secret"},
                    {"owner_id": "other"}, {"rounds": [{"round": 1, "raw": "private"}]}):
            with self.assertRaises(ValueError):
                self.peer.advance(job, "proposing", **bad)
        self.assertEqual(self.send("/" + detail["id"]), detail)

    def test_worker_cannot_add_a_third_attempt_or_skip_approval_and_test(self):
        created = self.send(body=intake())
        job = self.peer.read(created["id"])
        for next_status, fields in (
            ("proposing", {"round": 2}), ("editing", {}), ("published", {}),
            ("proposing", {"provider_attempts": 3}),
            ("proposing", {"rounds": [{"round": 1}, {"round": 2}]}),
        ):
            with self.subTest(next_status=next_status, fields=fields), self.assertRaises(ValueError):
                self.peer.advance(job, next_status, **fields)
        self.assertEqual(self.peer.read(created["id"]), job)

    def test_cancel_race_rolls_back_worker_transition_and_preserves_inflight_status(self):
        created = self.send(body=intake())
        job = self.peer.advance(self.peer.read(created["id"]), "proposing")
        job = self.peer.advance(job, "awaiting_edit", ref=str(uuid4()), review_id=str(uuid4()))
        append = self.peer.store.append_batch

        def after_cancel(*args, **kwargs):
            self.queue.cancel(self.principal, job["id"])
            return append(*args, **kwargs)

        with patch.object(self.peer.store, "append_batch", side_effect=after_cancel), \
                self.assertRaises(ConcurrentAppendError):
            self.peer.advance(job, "editing")
        result = self.send("/" + job["id"])
        self.assertTrue(result["cancel_requested"])
        self.assertEqual(result["status"], "awaiting_edit")
        self.assertEqual([e["status"] for e in result["events"]],
                         ["queued", "proposing", "awaiting_edit", "cancel_requested"])

    def test_cancel_race_with_revocation_leaves_no_intent(self):
        job = self.send(body=intake())
        append = self.queue.store.append_batch

        def after_revoke(*args, **kwargs):
            self.peer.credentials.revoke(self.alice.credential_id)
            return append(*args, **kwargs)

        with patch.object(self.queue.store, "append_batch", side_effect=after_revoke):
            self.send("/" + job["id"] + "/cancel", {}, expected=401)
        self.assertFalse(self.peer.read(job["id"])["cancel_requested"])

    def test_approval_credentials_must_match_the_workflow_credentials(self):
        with self.assertRaises(ValueError):
            ApprovalWebApp(self.inbox, origin=ORIGIN, workflows=self.peer)

    def test_event_cursor_end_returns_empty_and_uses_owner_scope(self):
        job = self.send(body=intake())
        path = "/" + job["id"] + "/events"
        self.assertEqual(self.send(path, headers=[(b"x-events-after", b"1")]), {"events": []})
        self.send(path, headers=[(b"x-events-after", b"51")], expected=400)
        self.send(path, headers=[(b"x-events-after", b"1")], grant=self.bob, expected=404)
