"""In-process ASGI transport with a real SQLite store and separate writer."""

import asyncio
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.approvals import ApprovalError, stream
from aetheros.approvals.web import ApprovalWebApp
from aetheros.ledger import ConcurrentAppendError
from test_approval_web import exchange
import test_workbench_api as support


class StreamTests(unittest.TestCase):
    def setUp(self):
        self.base = support.WorkbenchTests()
        self.addCleanup(self.base.doCleanups)
        self.base.setUp()
        self.writer = self.base.peer
        self.key = self.base.send(body=support.intake())["id"]
        self.path = "/api/workflows/" + self.key + "/events"
        self.accept = (b"accept", b"text/event-stream")
        self.token = self.base.alice.token
        self.enterContext(patch.object(stream, "INTERVAL", 0.005))

    def request(self, *headers, **kwargs):
        kwargs.setdefault("token", self.token)
        return asyncio.run(exchange(self.base.app, path=self.path,
                                    headers=(self.accept, *headers), **kwargs))

    def test_guards_before_headers(self):
        for token, status in [(None, 401), (self.base.bob.token, 404)]:
            result = self.request(token=token)
            self.assertEqual(result[0], status)
            self.assertNotIn(b"queued", result[2])
        self.assertEqual(self.request(query=b"after=1")[0], 400)
        self.assertEqual(self.request(method="POST", body=b"{}")[0], 405)
        self.base.app = ApprovalWebApp(self.base.inbox, origin=support.ORIGIN)
        self.assertEqual(self.request()[0], 404)

    def test_cursor_canonical_and_never_skips_future_events(self):
        for value in (b"-1", b"00", b" 1", b"51", b"x", b""):
            self.assertEqual(self.request((b"last-event-id", value))[0], 400)
        self.assertEqual(self.request((b"last-event-id", b"2"))[0], 409)
        self.assertEqual(self.request((b"x-events-after", b"1"))[0], 400)
        header = (b"last-event-id", b"1")
        self.assertEqual(self.request(header, header)[0], 400)

    async def collect(self, *, after=0, on_chunk=None):
        disconnected = asyncio.Event()
        messages = []

        async def receive():
            await disconnected.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            messages.append(message)
            if on_chunk and "body" in message:
                on_chunk(message["body"], disconnected)

        scope = {"type": "http", "method": "GET", "path": self.path, "scheme": "https",
                 "headers": [(b"host", b"approvals.example.test"), self.accept,
                             (b"authorization", b"Bearer " + self.token.encode()),
                             (b"last-event-id", str(after).encode())]}
        await asyncio.wait_for(self.base.app(scope, receive, send), timeout=2)
        self.assertEqual(messages[0]["status"], 200)
        headers = dict(messages[0]["headers"])
        self.assertIn(b"text/event-stream", headers[b"content-type"])
        self.assertIn(b"no-store", headers[b"cache-control"])
        self.assertEqual(headers[b"x-accel-buffering"], b"no")
        self.assertNotIn(b"content-length", headers)
        body = b"".join(m["body"] for m in messages[1:])
        self.assertNotIn(self.token.encode(), body)
        return body.decode()

    def test_disconnect_and_resume_after_reopen(self):
        before = self.writer.read(self.key)
        first = asyncio.run(self.collect(on_chunk=lambda _, event: event.set()))
        self.assertEqual(before, self.writer.read(self.key))
        self.assertIn("id: 1\n", first)
        job = self.writer.advance(before, "proposing")
        self.writer.advance(job, "failed", reason="private_diagnostic")
        self.base.app.workflows = self.base.host()
        rest = asyncio.run(self.collect(after=1))
        self.assertNotIn("id: 1\n", rest)
        self.assertNotIn("private_diagnostic", rest)
        self.assertIn("event: end", rest)
        self.assertEqual([line for line in rest.splitlines() if line.startswith("id:")],
                         ["id: 2", "id: 3"])
        self.assertEqual(asyncio.run(self.collect(after=3)), "event: end\ndata: {}\n\n")

    def test_live_appends_and_only_public_fields(self):
        job = self.writer.read(self.key)

        def advance(body, _):
            nonlocal job
            if b"queued" in body:
                job = self.writer.advance(job, "proposing")
            elif b"proposing" in body:
                job = self.writer.advance(job, "awaiting_edit", ref=str(uuid4()), review_id=str(uuid4()))
            elif b"awaiting_edit" in body:
                job = self.writer.advance(job, "editing")
            elif b"editing" in body:
                job = self.writer.advance(job, "unknown", reason="unconfirmed")

        data = asyncio.run(self.collect(on_chunk=advance))
        rows = [json.loads(line[6:]) for line in data.splitlines() if line.startswith("data: {")][:-1]
        self.assertEqual([e["status"] for e in rows], ["queued", "proposing", "awaiting_edit",
                                                       "editing", "unknown"])
        self.assertTrue(all(set(e) == {"at", "round", "status"} for e in rows))

    def test_revocation_stops_open_stream_before_next_batch(self):
        def revoke(body, _):
            if b"queued" in body:
                self.writer.credentials.revoke(self.base.alice.credential_id)
                self.writer.advance(self.writer.read(self.key), "proposing")

        data = asyncio.run(self.collect(on_chunk=revoke))
        self.assertIn("event: unauthorized", data)
        self.assertNotIn("proposing", data)
        self.assertEqual(self.request()[0], 401)

    def test_heartbeat_disconnect_is_read_only(self):
        data = asyncio.run(self.collect(after=1, on_chunk=lambda _, event: event.set()))
        self.assertEqual(data, ": heartbeat\n\n")
        self.assertEqual(len(self.writer.read(self.key)["events"]), 1)

    def test_cancel_fences_observation_with_stale_head(self):
        self.writer.agent = True
        job = self.writer.advance(self.writer.read(self.key), "proposing")
        with self.assertRaises(ValueError):
            self.writer.record_read(job, "read")
        job = self.writer.record_read(job, "search")
        with self.assertRaises(ValueError):
            self.writer.record_read(job, "search")
        self.writer.cancel(self.base.principal, self.key)
        with self.assertRaises(ConcurrentAppendError):
            self.writer.record_read(job, "read")
        with self.assertRaises(ApprovalError):
            self.base.queue.read(self.key)

    def test_planned_rotation_does_not_consume_a_sequence_number(self):
        with patch.object(stream, "LIFETIME", 0):
            self.assertEqual(asyncio.run(self.collect()), "event: renew\ndata: {}\n\n")
        self.assertEqual(len(self.writer.read(self.key)["events"]), 1)

    def test_reader_disappearing_during_send_cannot_advance_job(self):
        def broken_pipe(_, __):
            raise BrokenPipeError()

        before = self.writer.read(self.key)
        asyncio.run(self.collect(on_chunk=broken_pipe))
        self.assertEqual(self.writer.read(self.key), before)

    def test_retrieval_events_survive_reopen_without_advancing_scheduler(self):
        self.writer.agent = True
        job = self.writer.advance(self.writer.read(self.key), "proposing")
        for action in ("search", "read", "read"):
            job = self.writer.record_read(job, action)
            self.assertEqual(job["status"], "proposing")
        with self.assertRaises(ValueError):
            self.writer.record_read(job, "read")
        self.writer.advance(job, "blocked", reason="missing_evidence")
        self.base.app.workflows = self.base.host()
        self.base.app.workflows.agent = True
        data = asyncio.run(self.collect(after=2))
        self.assertEqual([json.loads(line[6:])["status"] for line in data.splitlines()
                          if line.startswith("data: ") and line != "data: {}"],
                         ["search", "read", "read", "blocked"])
