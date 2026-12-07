"""ASGI boundary contracts; real browser rendering is verified separately in CI."""

import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import threading
import unittest

from aetheros.approvals import ApprovalError, AuthenticatedPrincipal
from aetheros.approvals.web import ApprovalWebApp


ORIGIN = "https://approvals.example.test"
OWNER_TOKEN = "owner_" + "a" * 48
OTHER_TOKEN = "other_" + "b" * 48
REVIEW_ID = "90713754-3b9c-454b-9605-a451efc81270"
OTHER_ID = "dd5e680a-1ab7-4c6c-a1c0-84f81a23ce23"
PRIVATE_TEXT = '</script><img src=x onerror="window.privateExecuted=true">私有修改'


class Credentials:
    def __init__(self):
        self.error = None
        self.expires_at = datetime.now(timezone.utc) + timedelta(hours=1)

    def authenticate(self, token):
        if self.error:
            raise self.error
        owner = {OWNER_TOKEN: "owner:alice", OTHER_TOKEN: "owner:bob"}.get(token)
        if owner is None:
            raise ApprovalError("credential_unknown", 401)
        return AuthenticatedPrincipal(
            owner, "credential:" + owner, "auth:" + owner, "a" * 64, self.expires_at,
        )


class Inbox:
    def __init__(self):
        self.credentials = Credentials()
        common = {
            "kind": "workspace", "request_id": "workspace-approval:exact-request",
            "action_digest": "sha256:" + "c" * 64, "review_digest": "d" * 64,
            "expires_at": self.credentials.expires_at.isoformat(), "status": "pending",
            "summary": "修复加法函数", "details": {"path": "example.py", "unified_diff": PRIVATE_TEXT},
        }
        self.reviews = {
            REVIEW_ID: {**common, "review_id": REVIEW_ID, "owner_id": "owner:alice"},
            OTHER_ID: {**common, "review_id": OTHER_ID, "owner_id": "owner:bob"},
        }
        self.decisions = 0
        self.executions = 0
        self.fail = None

    def list_reviews(self, principal):
        return [deepcopy(value) for value in self.reviews.values() if value["owner_id"] == principal.owner_id]

    def get_review(self, principal, review_id):
        if self.fail:
            raise self.fail
        value = self.reviews.get(review_id)
        if value is None or value["owner_id"] != principal.owner_id:
            raise ApprovalError("review_not_found", 404)
        return deepcopy(value)

    def record_decision(self, principal, review_id, **values):
        review = self.get_review(principal, review_id)
        if any(values[key] != review[key] for key in ("request_id", "action_digest", "review_digest")):
            raise ApprovalError("review_changed", 409)
        if review["status"] != "pending":
            raise ApprovalError("decision_conflict", 409)
        self.reviews[review_id]["status"] = values["decision"]
        self.decisions += 1
        return self.get_review(principal, review_id)

    def execute(self, *args, **kwargs):
        self.executions += 1
        raise AssertionError("web requests must never dispatch")


async def exchange(app, *, path="/api/reviews", method="GET", token=OWNER_TOKEN,
                   headers=(), body=b"", chunks=None, scheme="https", query=b"", host=None,
                   raw_path=None):
    request_headers = [(b"host", (host or "approvals.example.test").encode())]
    if token is not None:
        request_headers.append((b"authorization", ("Bearer " + token).encode()))
    if body or method == "POST":
        request_headers.extend([
            (b"content-length", str(len(body)).encode()),
            (b"content-type", b"application/json"),
            (b"origin", ORIGIN.encode()),
        ])
    for name, value in headers:
        if value is None:
            request_headers = [(key, item) for key, item in request_headers if key != name]
        else:
            request_headers.append((name, value))
    messages = chunks or [{"type": "http.request", "body": body, "more_body": False}]
    received = 0
    sent = []

    async def receive():
        nonlocal received
        index = received
        received += 1
        return messages[index] if index < len(messages) else {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http", "scheme": scheme, "method": method, "path": path,
        "raw_path": raw_path if raw_path is not None else path.encode(),
        "query_string": query, "headers": request_headers,
    }
    await app(scope, receive, send)
    start = sent[0]
    return start["status"], dict(start["headers"]), b"".join(item.get("body", b"") for item in sent[1:]), received


class ApprovalWebTests(unittest.TestCase):
    def setUp(self):
        self.inbox = Inbox()
        self.app = ApprovalWebApp(self.inbox, origin=ORIGIN)

    def request(self, **kwargs):
        return asyncio.run(exchange(self.app, **kwargs))

    def decision_body(self, decision="approved"):
        review = self.inbox.reviews[REVIEW_ID]
        return json.dumps({key: review[key] for key in ("request_id", "action_digest", "review_digest")}
                          | {"decision": decision}).encode()

    def decide(self, **kwargs):
        defaults = {"path": "/api/reviews/" + REVIEW_ID + "/decision", "method": "POST",
                    "body": self.decision_body()}
        defaults.update(kwargs)
        return self.request(**defaults)

    def test_only_explicit_loopback_http_can_disable_https_requirement(self):
        for origin, enabled in [
            ("http://127.0.0.1:8080", False), ("http://example.test", True),
            ("https://user:secret@example.test", False), ("https://example.test/", False),
            ("https://example.test?token=secret", False), ("https://example.test#x", False),
        ]:
            with self.subTest(origin=origin):
                with self.assertRaises(ValueError):
                    ApprovalWebApp(self.inbox, origin=origin, allow_loopback_http=enabled)
        for origin in ("http://127.0.0.1:8080", "http://localhost:8080", "http://[::1]:8080"):
            ApprovalWebApp(self.inbox, origin=origin, allow_loopback_http=True)

    def test_anonymous_static_shell_contains_no_private_review_or_credentials(self):
        for path, media in [("/", b"text/html"), ("/app.js", b"text/javascript"), ("/style.css", b"text/css")]:
            with self.subTest(path=path):
                status, headers, body, _ = self.request(path=path, token=None)
                self.assertEqual(status, 200)
                self.assertTrue(headers[b"content-type"].startswith(media))
                self.assertNotIn(OWNER_TOKEN.encode(), body)
                self.assertNotIn(PRIVATE_TEXT.encode(), body)
                self.assertIn(b"frame-ancestors 'none'", headers[b"content-security-policy"])
                self.assertNotIn(b"unsafe-inline", headers[b"content-security-policy"])

    def test_me_exposes_only_authenticated_identity_and_expiry(self):
        status, headers, body, _ = self.request(path="/api/me")
        self.assertEqual(status, 200)
        value = json.loads(body)
        self.assertEqual(set(value), {"owner_id", "credential_id", "expires_at"})
        self.assertEqual(value["owner_id"], "owner:alice")
        self.assertNotIn(OWNER_TOKEN.encode(), body)
        self.assertIn(b"no-store", headers[b"cache-control"])
        self.assertNotIn(b"set-cookie", headers)
        self.assertNotIn(b"access-control-allow-origin", headers)

    def test_unknown_expired_and_revoked_credentials_are_indistinguishable(self):
        outcomes = []
        for error in [None, ApprovalError("credential_expired", 401), ApprovalError("credential_revoked", 403)]:
            self.inbox.credentials.error = error
            outcomes.append(self.request(token="invalid")[0:3:2])
        outcomes.append(self.request(token=None)[0:3:2])
        self.assertTrue(all(status == 401 for status, _ in outcomes))
        self.assertEqual(len({body for _, body in outcomes}), 1)
        self.assertEqual(self.inbox.decisions, 0)

    def test_cookie_query_or_duplicate_authorization_cannot_authenticate(self):
        cases = [
            {"token": None, "headers": [(b"cookie", ("token=" + OWNER_TOKEN).encode())]},
            {"token": None, "query": ("token=" + OWNER_TOKEN).encode()},
            {"headers": [(b"authorization", ("Bearer " + OTHER_TOKEN).encode())]},
        ]
        for values in cases:
            with self.subTest(values=values):
                status, _, body, _ = self.request(**values)
                self.assertIn(status, {400, 401})
                self.assertNotIn(b"owner:alice", body)
                self.assertNotIn(OWNER_TOKEN.encode(), body)

    def test_host_scheme_and_origin_are_fixed_without_forwarded_header_trust(self):
        cases = [
            {"host": "attacker.test"},
            {"headers": [(b"host", b"approvals.example.test")]},
            {"scheme": "http", "headers": [(b"x-forwarded-proto", b"https")]},
            {"host": "attacker.test", "headers": [(b"x-forwarded-host", b"approvals.example.test")]},
            {"headers": [(b"origin", b"https://attacker.test")]},
        ]
        for values in cases:
            with self.subTest(values=values):
                status, _, body, _ = self.request(**values)
                self.assertIn(status, {400, 403})
                self.assertNotIn(PRIVATE_TEXT.encode(), body)

    def test_owner_is_derived_from_credential_for_list_and_detail(self):
        status, _, body, _ = self.request()
        self.assertEqual(status, 200)
        self.assertEqual([item["review_id"] for item in json.loads(body)["reviews"]], [REVIEW_ID])
        own = self.request(path="/api/reviews/" + REVIEW_ID)
        self.assertEqual(own[0], 200)
        self.assertEqual(json.loads(own[2])["details"]["unified_diff"], PRIVATE_TEXT)
        self.assertTrue(own[1][b"content-type"].startswith(b"application/json"))
        other = self.request(path="/api/reviews/" + REVIEW_ID, token=OTHER_TOKEN)
        missing = self.request(path="/api/reviews/00000000-0000-0000-0000-000000000000")
        self.assertEqual(other[0], 404)
        self.assertEqual(other[2], missing[2])

    def test_exact_approved_and_denied_decisions_are_recorded_without_execution(self):
        for decision in ("approved", "denied"):
            with self.subTest(decision=decision):
                self.setUp()
                status, _, body, _ = self.decide(body=self.decision_body(decision))
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body)["status"], decision)
                self.assertEqual(self.inbox.decisions, 1)
                self.assertEqual(self.inbox.executions, 0)

    def test_cross_owner_decision_and_actor_injection_are_rejected(self):
        self.assertEqual(self.decide(token=OTHER_TOKEN)[0], 404)
        body = json.loads(self.decision_body()) | {"actor_id": "owner:alice"}
        self.assertEqual(self.decide(token=OTHER_TOKEN, body=json.dumps(body).encode())[0], 400)
        self.assertEqual(self.inbox.decisions, 0)
        self.assertEqual(self.inbox.executions, 0)

    def test_post_requires_exact_origin_and_json_without_encoding(self):
        cases = [
            ([(b"origin", None)], 403),
            ([(b"origin", None), (b"origin", b"null")], 403),
            ([(b"origin", None), (b"origin", b"https://attacker.test")], 403),
            ([(b"content-type", None), (b"content-type", b"text/plain")], 415),
            ([(b"content-encoding", b"gzip")], 415),
        ]
        for headers, expected in cases:
            with self.subTest(headers=headers):
                self.assertEqual(self.decide(headers=headers)[0], expected)
        self.assertEqual(self.inbox.decisions, 0)

    def test_duplicate_json_keys_extra_fields_invalid_utf8_and_wrong_types_are_rejected(self):
        normal = self.decision_body().decode()
        bodies = [
            (normal[:-1] + ', "decision":"denied"}').encode(),
            json.dumps(json.loads(normal) | {"user_id": "owner:alice"}).encode(),
            json.dumps(json.loads(normal) | {"decision": True}).encode(),
            json.dumps(json.loads(normal) | {"request_id": {"nested": "x"}}).encode(),
            json.dumps(json.loads(normal) | {"request_id": "\ud800"}).encode(),
            json.dumps(json.loads(normal) | {"action_digest": "bad\nline"}).encode(),
            b"[]", b"null", b"NaN", b"\xff", b"{}", b'{"decision":"approved"',
        ]
        for body in bodies:
            with self.subTest(body=body):
                self.assertEqual(self.decide(body=body)[0], 400)
        self.assertEqual(self.inbox.decisions, 0)

    def test_body_limit_is_enforced_for_declared_and_streamed_requests(self):
        status, _, _, receives = self.decide(body=b"x" * 4097)
        self.assertEqual((status, receives), (413, 0))
        status, _, _, _ = self.decide(
            body=b"", headers=[(b"content-length", None)],
            chunks=[{"type": "http.request", "body": b"x" * 3000, "more_body": True},
                    {"type": "http.request", "body": b"x" * 1097, "more_body": False}],
        )
        self.assertEqual(status, 413)
        self.assertEqual(self.inbox.decisions, 0)

    def test_framing_mismatch_and_disconnect_do_not_record_a_decision(self):
        cases = [
            {"headers": [(b"transfer-encoding", b"chunked")]},
            {"headers": [(b"content-length", b"5")]},
            {"chunks": [{"type": "http.request", "body": b"{}", "more_body": False}]},
            {"chunks": [{"type": "http.disconnect"}]},
        ]
        for values in cases:
            with self.subTest(values=values):
                self.assertEqual(self.decide(**values)[0], 400)
        self.assertEqual(self.inbox.decisions, 0)

    def test_noncanonical_ids_methods_and_execution_routes_are_unavailable(self):
        cases = [
            {"path": "/api/reviews/" + REVIEW_ID.upper()},
            {"path": "/api/reviews/../private"},
            {"path": "/api/reviews/" + REVIEW_ID, "raw_path": b"/api/reviews/%39"},
            {"path": "/api/reviews/" + REVIEW_ID + "/execute", "method": "POST"},
            {"path": "/api/credentials", "method": "POST"},
            {"method": "PUT"}, {"method": "DELETE"}, {"method": "OPTIONS"},
        ]
        for values in cases:
            with self.subTest(values=values):
                self.assertIn(self.request(**values)[0], {400, 404, 405})
        self.assertEqual(self.inbox.executions, 0)
        self.assertEqual(self.inbox.decisions, 0)

    def test_stale_review_conflict_is_preserved_without_private_exception_details(self):
        data = json.loads(self.decision_body()) | {"review_digest": "e" * 64}
        self.assertEqual(self.decide(body=json.dumps(data).encode())[0], 409)
        self.inbox.fail = RuntimeError(PRIVATE_TEXT + OWNER_TOKEN)
        status, _, body, _ = self.request(path="/api/reviews/" + REVIEW_ID)
        self.assertEqual(status, 500)
        self.assertNotIn(PRIVATE_TEXT.encode(), body)
        self.assertNotIn(OWNER_TOKEN.encode(), body)
        self.assertEqual(self.inbox.decisions, 0)

    def test_waiting_decision_does_not_block_other_http_requests(self):
        entered, release = threading.Event(), threading.Event()
        record = self.inbox.record_decision

        def blocked_record(*args, **kwargs):
            entered.set()
            if not release.wait(timeout=5):
                raise TimeoutError("test decision was not released")
            return record(*args, **kwargs)

        self.inbox.record_decision = blocked_record

        async def concurrent_requests():
            decision = asyncio.create_task(exchange(
                self.app, path="/api/reviews/" + REVIEW_ID + "/decision", method="POST",
                body=self.decision_body(),
            ))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                self.assertFalse(decision.done())
                static, identity = await asyncio.wait_for(asyncio.gather(
                    exchange(self.app, path="/", token=None),
                    exchange(self.app, path="/api/me"),
                ), timeout=2)
                self.assertEqual(static[0], 200)
                self.assertEqual(identity[0], 200)
                self.assertFalse(decision.done())
                self.assertEqual(self.inbox.decisions, 0)
            finally:
                release.set()
                result = await asyncio.wait_for(decision, timeout=2)
            self.assertEqual(result[0], 200)

        asyncio.run(concurrent_requests())
        self.assertEqual(self.inbox.decisions, 1)
        self.assertEqual(self.inbox.executions, 0)


if __name__ == "__main__":
    unittest.main()
