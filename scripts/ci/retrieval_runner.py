"""Private container entrypoint for a single reference snapshot. No model loop."""

import asyncio
import os
from pathlib import Path
import sys

sys.path[:0] = ["/opt/probe", "/opt/mcp", "/opt/deps", "/opt/hermes"]
from aetheros.retrieval.index import Index  # noqa: E402
from aetheros.retrieval.protocol import MAX_CALLS, MAX_FRAME, pack, unpack  # noqa: E402
from retrieval_hermes import session  # noqa: E402


def receive():
    line = sys.stdin.buffer.readline(MAX_FRAME + 1)
    if not line.endswith(b"\n"):
        raise ValueError("interrupted")
    return unpack(line)


def send(body):
    frame = pack(body) + b"\n"
    if len(frame) > MAX_FRAME:
        raise ValueError("frame too large")
    sys.stdout.buffer.write(frame)
    sys.stdout.buffer.flush()


async def run():
    config = receive()
    if set(config) != {"files", "target"}:
        raise ValueError("unexpected profile")
    index = Index(config["files"], config["target"])
    with Path("/tmp/snapshot.json").open("xb") as handle:
        handle.write(pack(config))
    async with session() as call:
        send({"ready": index.revision})
        for i in range(1, MAX_CALLS + 2):
            packet = receive()
            if packet == {"close": True}:
                break
            if (set(packet) != {"seq", "name", "arguments"} or type(packet["seq"]) is not int
                    or packet["seq"] != i or i > MAX_CALLS):
                raise ValueError("incorrect sequence")
            send({"seq": i, "result": await call(packet["name"], packet["arguments"])})
    send({"closed": True})


if __name__ == "__main__":
    os.umask(0o077)
    try:
        asyncio.run(run())
    except Exception:
        raise SystemExit(1) from None
