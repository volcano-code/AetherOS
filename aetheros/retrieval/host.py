"""Host-owned offline read session. Never install tools in a model registry."""

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from time import perf_counter_ns
from uuid import uuid4

from aetheros.effects.gateway import (
    DispatchDenied, DispatchGateway, DispatchScope, Outcome, ToolIdentity, content_digest,
)
from .protocol import MAX_CALLS, MAX_RESULT, PROTOCOL, SERVER_INFO, TOOLS, invoke, pack


_observer = ContextVar("verified_read_observer", default=None)


@contextmanager
def observe_reads(callback):
    """Limit progress notifications to the enclosing offline agent turn."""
    token = _observer.set(callback)
    try:
        yield
    finally:
        _observer.reset(token)


def _range(hit):
    return {key: hit[key] for key in ("path", "start", "end", "revision")}


class ReadSession:
    """Bind one trusted issue and one isolated peer to a finite set of reads.

    The offline experiment permits a host to approve a search per strategy and
    exact line reads of verified results. Caller data cannot grant permission.
    """

    def __init__(self, store, owner, job, index, peer, target, issue):
        if target != index.target:
            raise ValueError("target does not match the admitted snapshot")
        self.index, self.peer, self.issue = index, peer, issue
        self._binding = (index, index.target, index.revision, peer, issue)
        self._manifest = content_digest([PROTOCOL, SERVER_INFO, TOOLS])
        self._image = peer.image_id
        self._failed = False
        self._prepared = {}
        self._ranges = set()
        self._tools = {tool["name"]: content_digest(tool) for tool in TOOLS}
        self.measurements = []
        self.identity = content_digest({
            "target": target, "issue": issue, "revision": index.revision,
            "protocol": PROTOCOL, "server": SERVER_INFO, "tools": TOOLS,
            "transport": "docker-stdio-v1", "image": self._image,
        })
        scope = DispatchScope("retrieval-host", owner, job, str(uuid4()), str(uuid4()),
                              "retrieval-offline", self.identity, "hermes.mcp.stdio")
        self.gateway = DispatchGateway(store, scope)

    def _active(self):
        if (self._failed or self.peer.cancel.is_set() or self.peer.image_id != self._image
                or self._binding != (self.index, self.index.target, self.index.revision, self.peer, self.issue)
                or self._manifest != content_digest([PROTOCOL, SERVER_INFO, TOOLS])):
            raise DispatchDenied("retrieval session no longer admitted")

    def prepare(self, name, args):
        self._active()
        if (type(args) is not dict or len(self._prepared) >= MAX_CALLS
                or type(name) is not str or name not in self._tools
                or (name == "search" and (args.get("query") != self.issue or args.get("k") != 3))
                or (name == "read" and pack(args) not in self._ranges)):
            raise ValueError("outside the host read policy")
        started = perf_counter_ns()
        expected = invoke(self.index, name, args)
        direct = perf_counter_ns() - started
        tool = ToolIdentity(name, self._tools[name], self.identity)
        action = self.gateway.prepare(tool, args,
                                      expires_at=datetime.now(timezone.utc) + timedelta(seconds=15))
        self._prepared[action.action_digest] = (pack(expected), direct)
        return action

    def dispatch(self, action, approval):
        self._active()
        if action.action_digest not in self._prepared:
            raise DispatchDenied("action not prepared for this session")
        expected, direct = self._prepared[action.action_digest]
        permit = self.gateway.issue_permit(action, approval)
        name = action.tool.name

        def invoke_peer(args):
            self._active()
            started = perf_counter_ns()
            value = self.peer.call(name, args)
            elapsed = perf_counter_ns() - started
            self._active()
            encoded = pack(value)
            if len(encoded) > MAX_RESULT or encoded != expected:
                raise ValueError("result differs from reviewed snapshot")
            self.measurements.append((direct, elapsed))
            return value

        try:
            result = self.gateway.dispatch(action, permit, invoke_peer,
                                           classify_result=lambda _: Outcome.SUCCEEDED)
        except BaseException:
            self._failed = True
            raise
        if name == "search":
            self._ranges.update(pack(_range(hit)) for hit in result["citations"])
        observer = _observer.get()
        if observer is not None:
            observer(name)
        return result
