"""One networkless MCP stdio session. The host supplies a snapshot before startup."""

from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from aetheros.retrieval.index import Index
from aetheros.retrieval.protocol import (
    MAX_CALLS, MAX_FRAME, PROTOCOL, SERVER_INFO, TOOLS, invoke, pack, unpack,
)


def serve(index, reader, writer):
    seen = set()
    for i in range(MAX_CALLS + 4):
        data = reader.readline(MAX_FRAME + 1)
        if not data and i >= 3:
            return
        if i == MAX_CALLS + 3 or not data.endswith(b"\n"):
            raise ValueError("session budget")
        message = unpack(data)
        method, params = message.get("method"), message.get("params", {})
        expected = ("initialize", "notifications/initialized", "tools/list")
        if (set(message) - {"method", "id", "params", "jsonrpc"}
                or message.get("jsonrpc") != "2.0" or type(params) is not dict
                or method != (expected[i] if i < 3 else "tools/call")):
            raise ValueError("unexpected protocol message")
        if i == 1:
            if "id" in message or params:
                raise ValueError("invalid notification")
            continue
        key = message.get("id")
        if type(key) is not int or not 0 < key < 2**31 or key in seen:
            raise ValueError("unexpected request identity")
        seen.add(key)
        if i == 0:
            if (set(params) != {"protocolVersion", "capabilities", "clientInfo"}
                    or params["protocolVersion"] != PROTOCOL or params["capabilities"] != {}):
                raise ValueError("incompatible client")
            result = {"protocolVersion": PROTOCOL, "capabilities": {"tools": {}},
                      "serverInfo": SERVER_INFO}
        elif i == 2:
            if params:
                raise ValueError("unexpected discovery arguments")
            result = {"tools": TOOLS}
        else:
            if set(params) != {"name", "arguments"}:
                raise ValueError("unexpected tool call")
            payload = invoke(index, params["name"], params["arguments"])
            result = {"content": [{"type": "text", "text": pack(payload).decode()}], "isError": False}
        reply = pack({"jsonrpc": "2.0", "id": key, "result": result}) + b"\n"
        if len(reply) > MAX_FRAME:
            raise ValueError("response budget")
        writer.write(reply)
        writer.flush()


if __name__ == "__main__":
    try:
        snapshot = unpack(Path("/tmp/snapshot.json").read_bytes())
        serve(Index(snapshot["files"], snapshot["target"]), sys.stdin.buffer, sys.stdout.buffer)
    except Exception:
        raise SystemExit(1) from None
