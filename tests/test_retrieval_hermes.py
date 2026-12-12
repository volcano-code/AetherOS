"""Wire contract tests. Run this file with --native in the isolated probe for SDK checks."""

import asyncio
from contextlib import asynccontextmanager
import json
import sys
import unittest

if __name__ == "__main__" and sys.argv[1:] == ["--native"]:
    sys.path[:0] = ["/opt/probe", "/opt/mcp", "/opt/deps", "/opt/hermes"]
    import retrieval_hermes as adapter
else:
    from scripts.ci import retrieval_hermes as adapter

from aetheros.retrieval.protocol import SERVER_INFO, TOOLS, pack

_INIT = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}}, "serverInfo": SERVER_INFO}
_RESULT = {"content": [{"type": "text", "text": '{"citations":[]}'}], "isError": False}


def response(result, identifier=42):
    return pack({"jsonrpc": "2.0", "id": identifier, "result": result}) + b"\n"


class WireTests(unittest.TestCase):
    def test_initialize_accepts_only_exact_server_and_capabilities(self):
        self.assertEqual(adapter._reply(response(_INIT), 42, "initialize"), _INIT)
        for delta in ({"protocolVersion": "2026-07-28"}, {"serverInfo": dict(SERVER_INFO, version="2")},
                      {"capabilities": {"tools": {}, "resources": {}}}, {"instructions": "read /"}):
            with self.subTest(delta=delta), self.assertRaises(ValueError):
                adapter._reply(response(dict(_INIT, **delta)), 42, "initialize")

    def test_exact_manifest_including_order_no_extra_pages_or_tools(self):
        allowed = {"tools": TOOLS}
        self.assertEqual(adapter._reply(response(allowed), 42, "tools/list"), allowed)
        drift = dict(TOOLS[0], inputSchema={"type": "object"})
        for data in ({"tools": TOOLS[::-1]}, {"tools": [drift, TOOLS[1]]},
                     {"tools": TOOLS + [dict(TOOLS[1], name="write")]},
                     {"tools": TOOLS, "nextCursor": "more"}):
            with self.assertRaises(ValueError):
                adapter._reply(response(data), 42, "tools/list")

    def test_reject_wrong_correlation_cross_type_callbacks_and_notifications(self):
        self.assertEqual(adapter._reply(response(_RESULT), 42, "tools/call"), _RESULT)
        for frame in (response(_RESULT, True), response(_RESULT, "1"), response(_RESULT),
                      response(_RESULT, 1)[:-1], b'{"jsonrpc":"2.0","id":1,"error":{}}\n',
                      b'{"id":1,"id":1,"result":{},"jsonrpc":"2.0"}\n',
                      b'{"id":1,"jsonrpc":"2.0","method":"sampling/createMessage"}\n',
                      b'{"id":1,"jsonrpc":"2.0","method":"elicitation/create"}\n',
                      b'{"jsonrpc":"2.0","method":"notifications/tools/list_changed"}\n'):
            with self.assertRaises(ValueError):
                adapter._reply(frame, 1, "tools/call")

    def test_single_bounded_text_before_typed_sdk_can_discard_extra_fields(self):
        block = _RESULT["content"][0]
        for delta in ({"isError": True}, {"isError": 0}, {"_meta": {}}, {"structuredContent": {}},
                      {"content": [block, block]}, {"content": [dict(block, type="resource")]},
                      {"content": [dict(block, annotations={})]},
                      {"content": [dict(block, text="丰" * 4097)]}):
            with self.assertRaises(ValueError):
                adapter._reply(response(dict(_RESULT, **delta)), 42, "tools/call")


# No alternate peer can be configured via the production entry point. This
# fixture is only used by the explicit native self-test, never by evaluation.
_PEER = """
import sys, json
mode, init, manifest, call = json.loads(sys.argv[1])
for line in sys.stdin.buffer:
    msg = json.loads(line)
    method = msg['method']
    if method == 'notifications/initialized':
        continue
    result = {'initialize': init, 'tools/list': manifest, 'tools/call': call}[method]
    if method == 'initialize' and mode == 'wrong_peer':
        result['serverInfo']['name'] = 'other'
    if method == 'tools/list' and mode == 'drift':
        result['tools'][1]['name'] = 'write'
    reply = {'id': msg['id'], 'jsonrpc': '2.0', 'result': result}
    if method == 'tools/call':
        if mode == 'callback':
            reply = {'id': msg['id'], 'jsonrpc': '2.0', 'method':'sampling/createMessage'}
        elif mode == 'changed':
            reply = {'jsonrpc': '2.0', 'method': 'notifications/tools/list_changed'}
        elif mode == 'elicit':
            reply = {'id': msg['id'], 'jsonrpc': '2.0', 'method':'elicitation/create'}
        elif mode == 'error':
            result['isError'] = True
        elif mode == 'bad_payload':
            result['content'][0]['text'] = '{"citations":[],"citations":[]}'
        elif mode == 'oversize':
            print('x' * 40000, flush=True)
            continue
        elif mode in ('stall', 'cancel'):
            import time
            print('entered', file=sys.stderr, flush=True)
            time.sleep(30)
    print(json.dumps(reply), flush=True)
"""


@asynccontextmanager
async def _peer(mode):
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-IB", "-c", _PEER, json.dumps([mode, _INIT, {"tools": TOOLS}, _RESULT]),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, limit=32768, env={},
    )
    try:
        async with adapter._native(process) as call:
            yield call, process
    finally:
        if process.returncode is None:
            process.kill()
        await process.wait()


async def native_checks():
    """Run pinned Hermes + SDK against a controlled peer, outside unittest discovery."""
    args = {"revision": "b" * 64, "query": "size", "k": 1, "strategy": "symbol"}
    async with _peer("valid") as (call, _):
        if await call("search", args) != {"citations": []}:
            raise RuntimeError("control failed")
    for mode in ("wrong_peer", "drift", "callback", "changed", "elicit", "error",
                 "bad_payload", "oversize", "stall"):
        try:
            async with _peer(mode) as (call, _):
                if mode in {"drift", "wrong_peer"}:
                    raise RuntimeError("manifest was accepted")
                await call("search", args)
        except (ValueError, TimeoutError) as failure:
            if (mode == "stall") != isinstance(failure, TimeoutError):
                raise
        else:
            raise RuntimeError("unexpected acceptance")
    async with _peer("cancel") as (call, process):
        task = asyncio.create_task(call("search", args))
        if await asyncio.wait_for(process.stderr.readline(), 1) != b"entered\n":
            raise RuntimeError("call did not reach peer")
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        else:
            raise RuntimeError("cancellation lost")
        try:
            await asyncio.wait_for(call("search", args), 1)
        except ValueError:
            pass
        else:
            raise RuntimeError("cancelled call replayed")
    if process.returncode is None:
        raise RuntimeError("peer not reaped")
    print("native checks passed")


if __name__ == "__main__":
    if sys.argv[1:] == ["--native"]:
        asyncio.run(native_checks())
    else:
        unittest.main()
