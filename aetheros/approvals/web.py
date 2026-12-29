"""A small ASGI approval surface; authenticated decisions never dispatch work.

Serve behind an HTTPS ASGI server with the configured exact origin. Explicit
loopback HTTP is available for local development and isolated browser checks.
Credentials are supplied by the host, never minted by a web route.
The optional workbench can request a fresh repair only through a separately
configured local service and a dedicated submission route.
Synchronous service I/O runs outside the event loop. Cancellation after a
decision starts does not roll it back: clients must read the original receipt,
and this boundary never automatically retries a decision.
"""

from __future__ import annotations

import asyncio
from importlib.resources import files
import json
import re
from urllib.parse import urlsplit
from uuid import UUID

from . import ApprovalError
from .stream import MEDIA, ProgressStream


MAX_BODY_BYTES = 4096
MAX_HEADER_BYTES = 16384
_DECISION_FIELDS = {"request_id", "action_digest", "review_digest", "decision"}
_ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
_WORKBENCH_ASSETS = {
    "/evidence.js": ("evidence.js", "text/javascript; charset=utf-8"),
    "/evidence.css": ("evidence.css", "text/css; charset=utf-8"),
    "/causal.js": ("causal.js", "text/javascript; charset=utf-8"),
    "/causal.css": ("causal.css", "text/css; charset=utf-8"),
    "/projects.js": ("projects.js", "text/javascript; charset=utf-8"),
    "/projects.css": ("projects.css", "text/css; charset=utf-8"),
    "/": ("workbench.html", "text/html; charset=utf-8"),
    "/repair-runs.js": ("repair-runs.js", "text/javascript; charset=utf-8"),
    "/repair-runs.css": ("repair-runs.css", "text/css; charset=utf-8"),
    "/workbench.js": ("workbench.js", "text/javascript; charset=utf-8"),
    "/workbench.css": ("workbench.css", "text/css; charset=utf-8"),
}
_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'; object-src 'none'"
)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON member")
        result[key] = value
    return result


def _constant(_value):
    raise ValueError("non-finite JSON value")


def _canonical_uuid(value):
    try:
        return len(value) == 36 and str(UUID(value)) == value
    except (TypeError, ValueError, AttributeError):
        return False


class ApprovalWebApp:
    """Serve authenticated decisions and optional host-configured task intake."""

    def __init__(self, inbox, *, origin: str, allow_loopback_http: bool = False,
                 workflows=None, repair_live=None, projects=None):
        if type(origin) is not str or not origin.isascii():
            raise ValueError("origin must be an exact ASCII HTTP(S) origin")
        try:
            parsed = urlsplit(origin)
            port = parsed.port
            if (
                parsed.scheme not in {"https", "http"}
                or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or parsed.path or parsed.query or parsed.fragment
                or origin != parsed.scheme + "://" + parsed.netloc
                or parsed.netloc != parsed.netloc.lower()
                or any(char.isspace() or ord(char) < 32 for char in origin)
                or (port is not None and not 1 <= port <= 65535)
            ):
                raise ValueError
            if parsed.scheme == "http" and not (
                allow_loopback_http is True
                and parsed.hostname in {"127.0.0.1", "::1", "localhost"}
            ):
                raise ValueError
        except (ValueError, TypeError):
            raise ValueError("HTTPS is required unless loopback HTTP is explicitly enabled") from None
        if workflows is not None and workflows.credentials is not inbox.credentials:
            raise ValueError("workflows and reviews must share credentials")
        self.workflows = workflows
        self.repair_live = repair_live
        if projects is not None and (workflows is None or projects.queue is not workflows):
            raise ValueError("projects must use the authenticated queue")
        self.projects = projects
        self._assets = _WORKBENCH_ASSETS if workflows is not None else _ASSETS
        self.inbox = inbox
        self.origin = origin
        self._host = parsed.netloc
        self._scheme = parsed.scheme

    @staticmethod
    def _headers(scope):
        raw = scope.get("headers", [])
        if len(raw) > 64 or sum(len(key) + len(value) for key, value in raw) > MAX_HEADER_BYTES:
            raise ApprovalError("headers_too_large", 431)
        headers = {}
        for key, value in raw:
            try:
                name = key.decode("ascii").lower()
                text = value.decode("ascii")
            except (UnicodeError, AttributeError):
                raise ApprovalError("invalid_headers", 400) from None
            if not re.fullmatch(r"[!#$%&'*+.^_`|~0-9a-z-]+", name):
                raise ApprovalError("invalid_headers", 400)
            if any(ord(char) < 32 or ord(char) == 127 for char in text):
                raise ApprovalError("invalid_headers", 400)
            if name in headers:
                # Do not choose between duplicated authentication/framing/Host values.
                raise ApprovalError("duplicate_header", 400)
            headers[name] = text
        if "content-length" in headers and "transfer-encoding" in headers:
            raise ApprovalError("ambiguous_body_framing", 400)
        length = headers.get("content-length")
        if length is not None and not re.fullmatch(r"0|[1-9][0-9]{0,9}", length):
            raise ApprovalError("invalid_content_length", 400)
        return headers

    def _boundary(self, scope, headers):
        if scope.get("scheme") != self._scheme or headers.get("host", "").lower() != self._host:
            raise ApprovalError("origin_mismatch", 400)
        if scope.get("query_string", b""):
            raise ApprovalError("query_not_supported", 400)
        raw_path = scope.get("raw_path")
        if raw_path is not None and raw_path != scope.get("path", "").encode("ascii", "replace"):
            raise ApprovalError("noncanonical_path", 400)
        supplied_origin = headers.get("origin")
        if supplied_origin is not None and supplied_origin != self.origin:
            raise ApprovalError("cross_origin_request", 403)

    async def _authenticate(self, headers):
        value = headers.get("authorization", "")
        match = re.fullmatch(r"Bearer ([!-~]{1,512})", value)
        if match is None:
            raise ApprovalError("unauthorized", 401)
        try:
            return await asyncio.to_thread(self.inbox.credentials.authenticate, match.group(1))
        except ApprovalError:
            # Expiration, revocation and unknown credentials share one public response.
            raise ApprovalError("unauthorized", 401) from None

    async def _json_body(self, headers, receive):
        if headers.get("origin") != self.origin:
            raise ApprovalError("same_origin_required", 403)
        media_type = headers.get("content-type", "").lower().replace(" ", "")
        if media_type not in {"application/json", "application/json;charset=utf-8"}:
            raise ApprovalError("json_required", 415)
        if "content-encoding" in headers:
            raise ApprovalError("content_encoding_not_supported", 415)
        declared = headers.get("content-length")
        if declared is not None and int(declared) > MAX_BODY_BYTES:
            raise ApprovalError("body_too_large", 413)
        body = bytearray()
        try:
            async with asyncio.timeout(5):
                for _ in range(128):
                    message = await receive()
                    if message.get("type") != "http.request":
                        raise ApprovalError("incomplete_body", 400)
                    data = message.get("body", b"")
                    if type(data) is not bytes:
                        raise ApprovalError("invalid_body", 400)
                    body.extend(data)
                    if len(body) > MAX_BODY_BYTES:
                        raise ApprovalError("body_too_large", 413)
                    if not message.get("more_body", False):
                        break
                else:
                    raise ApprovalError("too_many_body_chunks", 400)
        except TimeoutError:
            raise ApprovalError("body_timeout", 408) from None
        if declared is not None and len(body) != int(declared):
            raise ApprovalError("content_length_mismatch", 400)
        try:
            value = json.loads(
                body.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_constant,
            )
        except (ValueError, UnicodeError, RecursionError):
            raise ApprovalError("invalid_json", 400) from None
        return value

    async def _decision_body(self, headers, receive):
        value = await self._json_body(headers, receive)
        if (
            type(value) is not dict or set(value) != _DECISION_FIELDS
            or any(type(item) is not str or not item or len(item) > 256 for item in value.values())
            or any(any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in item)
                   for item in value.values())
            or value["decision"] not in {"approved", "denied"}
        ):
            raise ApprovalError("invalid_decision", 400)
        return value

    async def _workflow(self, principal, method, path, headers, receive):
        if path == "/api/workflows":
            if method == "GET":
                return await asyncio.to_thread(self.workflows.list_workflows, principal)
            data = await self._json_body(headers, receive)
            return await asyncio.to_thread(self.workflows.submit, principal, data)
        match = re.fullmatch(r"/api/workflows/([^/]+)(/events|/cancel|/trace|/patch|/feedback)?", path)
        if match is None or not _canonical_uuid(match.group(1)):
            raise ApprovalError("not_found", 404)
        workflow_id, operation = match.groups()
        if operation == "/feedback":
            if method != "POST":
                raise ApprovalError("method_not_allowed", 405)
            data = await self._json_body(headers, receive)
            return await asyncio.to_thread(self.workflows.feedback, principal, workflow_id, data)
        if operation == "/cancel" and method == "POST":
            if await self._json_body(headers, receive) != {}:
                raise ApprovalError("invalid_cancel", 400)
            return await asyncio.to_thread(self.workflows.cancel, principal, workflow_id)
        if operation == "/cancel" or method != "GET":
            raise ApprovalError("method_not_allowed", 405)
        if operation == "/patch":
            return await asyncio.to_thread(self.workflows.patch, principal, workflow_id)
        if operation == "/trace":
            return await asyncio.to_thread(self.workflows.trace, principal, workflow_id)
        if operation == "/events" and headers.get("accept", "").lower() == "text/event-stream":
            stream = ProgressStream(self.workflows, principal, workflow_id, headers)
            await stream.read()  # Reject a missing owner or impossible cursor before HTTP 200.
            return stream
        value = await asyncio.to_thread(self.workflows.get_workflow, principal, workflow_id)
        if operation == "/events":
            after = headers.get("x-events-after", "0")
            if not re.fullmatch(r"0|[1-9][0-9]?", after) or int(after) > 50:
                raise ApprovalError("invalid_cursor", 400)
            return {"events": value["events"][int(after):]}
        return value

    async def _live_repair(self, principal, method, headers, receive):
        if self.repair_live is None:
            if method == "GET":
                return {"enabled": False}
            raise ApprovalError("repair_live_disabled", 403)
        if method == "GET":
            return await asyncio.to_thread(self.repair_live.snapshot, principal)
        data = await self._json_body(headers, receive)
        if (type(data) is not dict or set(data) != {"case"} or type(data["case"]) is not str
                or not re.fullmatch(r"Q[1-9][0-9]?", data["case"])):
            raise ApprovalError("invalid_repair_case", 400)
        # The opt-in service checks membership in the fixed case catalog. The
        # browser never supplies a repository, command, prompt, patch or path.
        await asyncio.to_thread(self.inbox.credentials.guard, principal)
        return await asyncio.to_thread(self.repair_live.submit, principal, data)

    async def _dispatch(self, scope, receive):
        headers = self._headers(scope)
        self._boundary(scope, headers)
        method, path = scope.get("method"), scope.get("path", "")
        if method not in {"GET", "POST"}:
            raise ApprovalError("method_not_allowed", 405)
        if method == "GET" and (
            headers.get("content-length", "0") != "0" or "transfer-encoding" in headers
        ):
            raise ApprovalError("get_body_not_supported", 400)
        if path in self._assets:
            if method != "GET":
                raise ApprovalError("method_not_allowed", 405)
            name, content_type = self._assets[path]
            return 200, files("aetheros.approvals").joinpath("static", name).read_bytes(), content_type
        if not path.startswith("/api/"):
            raise ApprovalError("not_found", 404)
        principal = await self._authenticate(headers)
        if path == "/api/me" and method == "GET":
            value = {
                "owner_id": principal.owner_id, "credential_id": principal.credential_id,
                "expires_at": principal.expires_at.isoformat(),
            }
        elif self.workflows is not None and path in (
            "/api/projects/evidence", "/api/projects/editing", "/api/projects/confirmation",
            "/api/projects/causal",
        ):
            if method != "GET":
                raise ApprovalError("method_not_allowed", 405)
            if path == "/api/projects/evidence":
                from aetheros.history.closeout import collect
            elif path == "/api/projects/causal":
                from aetheros.history.causal_report import dashboard as collect
            else:
                from functools import partial
                from aetheros.history.reliable_diagnostics import dashboard
                group = "blind" if path == "/api/projects/editing" else "extension"
                collect = partial(dashboard, group)
            try:
                value = await asyncio.to_thread(collect)
            except (ValueError, OSError, KeyError, TypeError, AttributeError, IndexError):
                raise ApprovalError("evidence_unavailable", 503) from None
            await asyncio.to_thread(self.inbox.credentials.guard, principal)
        elif self.workflows is not None and path == "/api/projects/benchmark" and method == "GET":
            from aetheros.history.eleven_recount import checked
            try:
                _, _, report = await asyncio.to_thread(checked)
            except (ValueError, OSError, KeyError):
                raise ApprovalError("benchmark_unavailable", 503) from None
            value = {"summary": report["summary"], "rows": report["rows"]}
            await asyncio.to_thread(self.inbox.credentials.guard, principal)
        elif self.workflows is not None and path == "/api/projects":
            if self.projects is None:
                if method != "GET":
                    raise ApprovalError("projects_disabled", 403)
                value = {"enabled": False}
            elif method == "GET":
                value = await asyncio.to_thread(self.projects.snapshot, principal)
            else:
                data = await self._json_body(headers, receive)
                value = await asyncio.to_thread(self.projects.submit, principal, data)
            await asyncio.to_thread(self.inbox.credentials.guard, principal)
        elif self.workflows is not None and path == "/api/repair-live":
            value = await self._live_repair(principal, method, headers, receive)
            await asyncio.to_thread(self.inbox.credentials.guard, principal)
        elif self.workflows is not None and path in {"/api/repair-runs", "/api/repair-runs/recount"}:
            if method != "GET":
                raise ApprovalError("method_not_allowed", 405)
            from aetheros.workbench.repair_runs import replay
            value = await asyncio.to_thread(replay, recount=path.endswith("/recount"))
            await asyncio.to_thread(self.inbox.credentials.guard, principal)
        elif self.workflows is not None and path.startswith("/api/workflows"):
            value = await self._workflow(principal, method, path, headers, receive)
            if isinstance(value, ProgressStream):
                return 200, value, MEDIA
        elif path == "/api/reviews" and method == "GET":
            value = {"reviews": await asyncio.to_thread(self.inbox.list_reviews, principal)}
        else:
            match = re.fullmatch(r"/api/reviews/([^/]+)(/decision)?", path)
            if match is None or not _canonical_uuid(match.group(1)):
                raise ApprovalError("not_found", 404)
            review_id, operation = match.groups()
            if operation is None and method == "GET":
                value = await asyncio.to_thread(self.inbox.get_review, principal, review_id)
            elif operation == "/decision" and method == "POST":
                data = await self._decision_body(headers, receive)
                value = await asyncio.to_thread(
                    self.inbox.record_decision, principal, review_id, **data,
                )
            else:
                raise ApprovalError("method_not_allowed", 405)
        return 200, json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8"), "application/json; charset=utf-8"

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope.get("type") == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope.get("type") != "http":
            return
        try:
            status, body, content_type = await self._dispatch(scope, receive)
        except ApprovalError as error:
            status = error.status_code if error.status_code in {400, 401, 403, 404, 405, 408, 409, 410, 413, 415, 422, 431, 503} else 500
            code = error.code if re.fullmatch(r"[a-z][a-z0-9_]{0,79}", str(error.code)) else "request_rejected"
            if status == 401:
                code = "unauthorized"
            body = json.dumps({"error": {"code": code}}).encode("utf-8")
            content_type = "application/json; charset=utf-8"
        except Exception:
            status, content_type = 500, "application/json; charset=utf-8"
            body = b'{"error":{"code":"internal_error"}}'
        response_headers = [
            (b"content-type", content_type.encode("ascii")),
            ((b"x-accel-buffering", b"no") if isinstance(body, ProgressStream)
             else (b"content-length", str(len(body)).encode("ascii"))),
            (b"cache-control", b"private, no-store"),
            (b"content-security-policy", _CSP.encode("ascii")),
            (b"x-content-type-options", b"nosniff"),
            (b"x-frame-options", b"DENY"),
            (b"referrer-policy", b"no-referrer"),
            (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
        ]
        if self._scheme == "https":
            response_headers.append((b"strict-transport-security", b"max-age=31536000"))
        if status == 401:
            response_headers.append((b"www-authenticate", b'Bearer realm="AetherOS"'))
        await send({"type": "http.response.start", "status": status, "headers": response_headers})
        if isinstance(body, ProgressStream):
            await body.send(receive, send)
        else:
            await send({"type": "http.response.body", "body": body})
