"""Pinned Hermes MCP client, only for the networkless retrieval probe.

Use Hermes's handshake, RPC lock, in-flight tracking and native stdio call.
Keep registration, discovery loops, callback traffic and reconnects outside
this surface. The 2.3.0 SDK's dispatcher seam lets us bound *raw* frames.
"""

import asyncio
from contextlib import AsyncExitStack, aclosing, asynccontextmanager
from importlib.metadata import version
import secrets
import sys

from aetheros.retrieval.protocol import (
    MAX_CALLS, MAX_FRAME, MAX_RESULT, PROTOCOL, SERVER_INFO, TOOLS, pack, unpack,
)

_INIT = {"protocolVersion": PROTOCOL, "capabilities": {"tools": {}}, "serverInfo": SERVER_INFO}
_TIMEOUT = 3


def _reply(data, identifier, method):
    if len(data) > MAX_FRAME or not data.endswith(b"\n"):
        raise ValueError("invalid frame")
    msg = unpack(data)
    if (set(msg) != {"jsonrpc", "id", "result"} or msg["jsonrpc"] != "2.0"
            or type(msg["id"]) is not int or msg["id"] != identifier
            or type(msg["result"]) is not dict):
        raise ValueError("uncorrelated response")
    result = msg["result"]
    if method == "initialize" and pack(result) == pack(_INIT):
        return result
    if method == "tools/list" and pack(result) == pack({"tools": TOOLS}):
        return result
    blocks = result.get("content")
    if (method != "tools/call" or set(result) != {"content", "isError"}
            or result["isError"] is not False or type(blocks) is not list or len(blocks) != 1
            or type(blocks[0]) is not dict or set(blocks[0]) != {"type", "text"}
            or blocks[0]["type"] != "text" or type(blocks[0]["text"]) is not str
            or len(blocks[0]["text"].encode()) > MAX_RESULT):
        raise ValueError("unapproved descriptor or result")
    return result


class _Wire:
    """One outstanding request, fresh ids and no server-to-client method channel."""

    def __init__(self, process):
        self.process = process
        self.ids = set()
        self.expected = None
        self.ready = False

    async def run(self, *_callbacks, task_status):
        # SDK lifecycle only. The requesting coroutine owns its one stdout read.
        task_status.started()
        await asyncio.Event().wait()

    async def _write(self, message):
        data = pack({"jsonrpc": "2.0", **message}) + b"\n"
        if len(data) > MAX_FRAME:
            raise ValueError("request too large")
        self.process.stdin.write(data)
        await self.process.stdin.drain()

    async def notify(self, method, params, opts=None):
        if (method != "notifications/initialized" or params is not None
                or self.ready or len(self.ids) != 1):
            raise ValueError("unapproved notification")
        await self._write({"method": method})
        self.ready = True

    async def send_raw_request(self, method, params, opts=None):
        if not self.ids:
            if (method != "initialize" or type(params) is not dict
                    or params.get("protocolVersion") != PROTOCOL or params.get("capabilities") != {}):
                raise ValueError("handshake mismatch")
        elif not self.ready or len(self.ids) >= MAX_CALLS + 2:
            raise ValueError("out of sequence")
        elif len(self.ids) == 1:
            if method != "tools/list" or params is not None:
                raise ValueError("discovery mismatch")
        elif method != "tools/call" or self.expected != pack(params):
            raise ValueError("dispatch mismatch")
        self.expected = None
        key = secrets.randbelow(2**31 - 1) + 1
        if key in self.ids:
            raise ValueError("duplicate request identity")
        self.ids.add(key)
        message = {"method": method, "id": key}
        if params is not None:
            message["params"] = params
        await self._write(message)
        return _reply(await self.process.stdout.readline(), key, method)


@asynccontextmanager
async def _native(process):
    from tools import mcp_tool
    from tools.mcp_tool_handlers import _call_tool_racing_stdio_death, _track_inflight_rpc

    if (version("mcp") != "2.3.0" or version("mcp-types") != "2.3.0"
            or not mcp_tool._ensure_mcp_sdk()):
        raise RuntimeError("required MCP SDK unavailable")
    server = mcp_tool.MCPServerTask(SERVER_INFO["name"])
    server._config = {"protocol": "legacy"}
    server._stdio_child_pids.add(process.pid)
    wire = _Wire(process)
    # Closing the SDK's task group separately preserves the original caller's
    # exception or cancellation, including a timeout at the host boundary.
    async with aclosing(AsyncExitStack()) as stack:
        server.session = await stack.enter_async_context(mcp_tool.ClientSession(dispatcher=wire))
        async with asyncio.timeout(_TIMEOUT):
            await server._negotiate_session(server.session, _TIMEOUT)
            await server.session.list_tools()
        usable = True

        async def call(name, arguments):
            nonlocal usable
            if not usable or name not in ("search", "read") or type(arguments) is not dict:
                raise ValueError("call unavailable")
            usable = False  # No retry after cancellation or any invalid exchange.
            wire.expected = pack({"name": name, "arguments": arguments})
            async with asyncio.timeout(_TIMEOUT), server._rpc_lock, _track_inflight_rpc(
                server, server.name, name, retry_safe=False,
            ):
                result = await _call_tool_racing_stdio_death(server, server.name, name, arguments)
            data = unpack(result.content[0].text.encode())
            if set(data) != {"citations"} or type(data["citations"]) is not list:
                raise ValueError("unexpected result type")
            usable = True
            return data

        try:
            yield call
        finally:
            usable = False


@asynccontextmanager
async def session():
    """No command, environment, endpoint or tool configuration from the request."""
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-IB", "/opt/probe/retrieval_server.py",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, limit=MAX_FRAME, env={}, cwd="/tmp",
    )
    try:
        async with _native(process) as call:
            yield call
        process.stdin.close()
        async with asyncio.timeout(1):
            if await process.stdout.read(1) or await process.wait() != 0:
                raise ValueError("unexpected output or unclean exit")
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            async with asyncio.timeout(1):
                while await process.stdout.read(MAX_FRAME):
                    pass
                await process.wait()
