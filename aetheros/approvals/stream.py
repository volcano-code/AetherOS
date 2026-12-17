"""Short-lived, owner-checked SSE subscriptions to a durable workbench prefix."""

import asyncio
import json
import re

from . import ApprovalError

MEDIA = "text/event-stream; charset=utf-8"
INTERVAL = 0.75
HEARTBEAT = 6
LIFETIME = 60


async def _disconnect(receive):
    while True:
        if (await receive())["type"] == "http.disconnect":
            return


class ProgressStream:
    def __init__(self, queue, principal, workflow_id, headers):
        self.queue, self.principal, self.workflow_id = queue, principal, workflow_id
        after = headers.get("last-event-id", "0")
        if ("x-events-after" in headers or not re.fullmatch(r"0|[1-9][0-9]?", after)
                or int(after) > 50):
            raise ApprovalError("invalid_cursor", 400)
        self.cursor = int(after)

    async def read(self):
        events, terminal = await asyncio.to_thread(
            self.queue.progress, self.principal, self.workflow_id,
        )
        if self.cursor > len(events):
            raise ApprovalError("cursor_ahead", 409)
        return events, terminal

    async def send(self, receive, send):
        async def write(data, more=True):
            async with asyncio.timeout(5):
                await send({"type": "http.response.body", "body": data, "more_body": more})

        disconnected = asyncio.create_task(_disconnect(receive))
        clock = asyncio.get_running_loop().time
        deadline = clock() + LIFETIME
        heartbeat = 0
        try:
            while not disconnected.done() and clock() < deadline:
                # Repeat the owner/revocation check after headers and for each batch.
                try:
                    events, terminal = await self.read()
                except ApprovalError as error:
                    if error.status_code == 401:
                        await write(b"event: unauthorized\ndata: {}\n\n", False)
                        return
                    await write(b"", False)
                    return
                if disconnected.done():
                    return
                frames = []
                for number, row in enumerate(events[self.cursor:], self.cursor + 1):
                    payload = json.dumps(row, separators=(",", ":"))
                    frames.append(f"id: {number}\nevent: progress\ndata: {payload}\n\n")
                if terminal:
                    frames.append("event: end\ndata: {}\n\n")
                if frames or clock() >= heartbeat:
                    await write(("".join(frames) or ": heartbeat\n\n").encode(), not terminal)
                    heartbeat = clock() + HEARTBEAT
                    self.cursor = len(events)
                if terminal:
                    return
                await asyncio.wait({disconnected}, timeout=INTERVAL)
            if not disconnected.done():
                await write(b"event: renew\ndata: {}\n\n", False)
        except (TimeoutError, OSError):
            # A disconnected or stalled reader never owns a worker or an execution lease.
            return
        finally:
            disconnected.cancel()
            await asyncio.gather(disconnected, return_exceptions=True)
