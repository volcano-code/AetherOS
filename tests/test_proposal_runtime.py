"""In-memory protocol and synthetic Docker inspection contracts. No daemon or model."""

import asyncio
import hashlib
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from aetheros.integrations.hermes import proposal_runtime as runtime
from aetheros.integrations.hermes.completion import AdmissionError, MODEL
from aetheros.ledger.models import canonical_json


IMAGE = "sha256:" + "a" * 64
CID = "b" * 64
REQUEST = {"goal": "private issue 正文", "model": MODEL}
SESSION = {"type": "session_started", "session_id": "private-session"}
CALL = {
    "type": "completion_request", "model": MODEL,
    "prompt_sha256": hashlib.sha256(REQUEST["goal"].encode()).hexdigest(),
}
ANSWER = {"content": "private answer"}
RESULT = {
    "type": "result", "session_id": SESSION["session_id"], "model": MODEL,
    "provider": "custom", "base_url": "http://127.0.0.1:49152/v1",
    "python": "3.14.9", "failed": False, "interrupted": False,
    "final_response": ANSWER["content"], "requests": 1,
    "denied_metadata": 2, "plugins": 3, "plugin_digest": "e" * 64,
}


def frames(*events):
    return b"".join(canonical_json(event).encode() + b"\n" for event in events)


def reader(raw):
    stream = asyncio.StreamReader(limit=runtime.MAX_OUTPUT)
    stream.feed_data(raw)
    stream.feed_eof()
    return stream


def process(raw, code=0):
    return SimpleNamespace(
        stdin=Mock(drain=AsyncMock()), stdout=reader(raw), stderr=reader(b""),
        wait=AsyncMock(return_value=code), returncode=code,
    )


def inspection():
    return {
        "Id": CID, "Image": IMAGE, "State": {"Status": "created"}, "Mounts": [],
        "Config": {
            "Labels": {
                "io.aetheros.hermes": runtime.EXPECTED_HERMES_SHA,
                "io.aetheros.lock": runtime.LOCK,
                "io.aetheros.bridge": runtime.bridge_digest(),
            },
            "Entrypoint": ["/opt/python/bin/python", "-IB", "/opt/bridge/proposal_bridge.py"],
            "Cmd": None, "WorkingDir": "/opt/hermes", "User": "65532:65532",
        },
        "HostConfig": {
            "Binds": None, "NetworkMode": "none", "ReadonlyRootfs": True,
            "Privileged": False, "CapAdd": None, "CapDrop": ["ALL"],
            "SecurityOpt": ["no-new-privileges"], "PidsLimit": 64,
            "Memory": 1024**3, "MemorySwap": 1024**3, "NanoCpus": 2_000_000_000,
            "LogConfig": {"Type": "none"}, "RestartPolicy": {"Name": "no"},
            "Tmpfs": {"/tmp": "rw,nosuid,noexec,nodev,size=64m,mode=1777"},
        },
    }


class BridgeProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.broker = SimpleNamespace(exchange=AsyncMock(return_value=ANSWER), content=ANSWER["content"])
        self.evidence = {}

    async def test_one_exchange_records_only_bounded_metadata(self):
        packet = frames(SESSION, CALL, RESULT)
        proc = process(packet)
        await runtime._exchange(proc, REQUEST, self.broker, self.evidence)
        self.broker.exchange.assert_awaited_once_with(CALL)
        sent = b"".join(call.args[0] for call in proc.stdin.write.call_args_list)
        self.assertEqual(sent, frames(REQUEST, ANSWER))
        self.assertEqual(proc.stdin.drain.await_count, 2)
        proc.stdin.close.assert_called_once()
        proc.wait.assert_awaited_once()
        self.assertEqual(self.evidence, {
            "session_sha256": hashlib.sha256(SESSION["session_id"].encode()).hexdigest(),
            "python": "3.14.9", "requests": 1, "denied_metadata": 2,
            "plugins": 3, "plugin_digest": "e" * 64, "stdout_bytes": len(packet),
        })

    async def test_bad_order_or_session_cannot_trigger_provider(self):
        for packet in (
            b"", b"[]\n", b"\xff\n", frames(CALL), frames(SESSION, RESULT), frames(SESSION, SESSION),
            frames(SESSION, CALL).rstrip(), frames(dict(SESSION, session_id="a\nb"), CALL),
            frames(dict(SESSION, session_id="a" * 257), CALL),
            frames(dict(SESSION, unexpected="more"), CALL),
            b'{"type":"error","type":"session_started","session_id":"x"}\n' + frames(CALL),
        ):
            with self.subTest(packet=packet), self.assertRaises(AdmissionError):
                await runtime._exchange(process(packet), REQUEST, self.broker, self.evidence)
        self.broker.exchange.assert_not_awaited()

    async def test_no_second_call_or_success_on_trailing_bytes_or_client_failure(self):
        for packet, code in (
            (frames(SESSION, CALL, CALL, RESULT), 0),
            (frames(SESSION, CALL, RESULT) + b"x", 0),
            (frames(SESSION, CALL, RESULT), 1),
        ):
            self.broker.exchange.reset_mock()
            with self.subTest(code=code, packet=packet), self.assertRaises(AdmissionError):
                await runtime._exchange(process(packet, code), REQUEST, self.broker, self.evidence)
            self.broker.exchange.assert_awaited_once_with(CALL)
            self.assertNotIn("stdout_bytes", self.evidence)

    async def test_uncorrelated_reply_is_never_accepted(self):
        for key, value in (
            ("session_id", "other"), ("model", "other"), ("provider", "other"),
            ("python", "3.13.1"), ("base_url", "http://127.0.0.1:80/v1?x=1"),
            ("base_url", "http://remote.invalid:80/v1"), ("failed", 0),
            ("base_url", "http://127.0.0.1:65536/v1"), ("base_url", 1),
            ("unexpected", "data"), ("plugin_digest", None),
            ("interrupted", True), ("requests", True), ("requests", 2),
            ("final_response", "rewritten"), ("denied_metadata", -1),
            ("plugins", 4096), ("plugins", True), ("plugin_digest", "x" * 64),
        ):
            packet = frames(SESSION, CALL, {**RESULT, key: value})
            with self.subTest(key=key, value=value), self.assertRaisesRegex(
                AdmissionError, "uncorrelated_result"
            ):
                await runtime._exchange(process(packet), REQUEST, self.broker, self.evidence)
            self.assertNotIn("private", repr(self.evidence))

    async def test_budget_enforced_before_write_and_across_multiple_stdout_lines(self):
        proc = process(b"")
        with self.assertRaisesRegex(AdmissionError, "input_budget"):
            await runtime._exchange(proc, {"goal": "中" * 100_000}, self.broker, self.evidence)
        proc.stdin.write.assert_not_called()
        # Each individual line fits. The complete transcript must fit too.
        padding = b" " * (runtime.MAX_OUTPUT // 2)
        oversized = padding + frames(SESSION) + padding + frames(CALL)
        with self.assertRaisesRegex(AdmissionError, "stdout_protocol"):
            await runtime._exchange(process(oversized), REQUEST, self.broker, self.evidence)
        self.broker.exchange.assert_not_awaited()

    async def test_overlong_line_kills_attached_client_without_calling_provider(self):
        proc = process(b"x" * (runtime.MAX_OUTPUT + 1))
        proc.returncode = None
        proc.kill = Mock()
        with (
            patch.object(asyncio, "create_subprocess_exec", return_value=proc) as spawn,
            self.assertRaisesRegex(AdmissionError, "^stdout_protocol$"),
        ):
            await runtime._attached("/private", CID, REQUEST, self.broker, self.evidence)
        self.broker.exchange.assert_not_awaited()
        self.assertEqual(spawn.call_args.kwargs["limit"], runtime.MAX_OUTPUT)
        self.assertEqual(set(spawn.call_args.kwargs["env"]), {"PATH", "LANG"})
        proc.kill.assert_called_once()
        proc.wait.assert_awaited_once()

    async def test_diagnostic_bytes_counted_without_logging_the_body(self):
        limit = b"x" * runtime.MAX_OUTPUT
        self.assertEqual(await runtime._bounded_stderr(reader(limit)), len(limit))
        with self.assertRaisesRegex(AdmissionError, "^stderr_limit$"):
            await runtime._bounded_stderr(reader(limit + b"private"))


class IsolationTests(unittest.IsolatedAsyncioTestCase):
    def test_only_pinned_image_identifiers_are_admitted(self):
        for value in ("latest", "sha256:abc", "0" * 64, IMAGE + "\n"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                runtime.DockerProposalRuntime(value)

    def test_inspect_rejects_image_process_or_sandbox_drift(self):
        runtime._check_container(inspection(), IMAGE)
        for field, value in (
            ("Image", "sha256:" + "c" * 64), ("State.Status", "running"),
            ("Mounts", [{"Destination": "/data"}]), ("Config.Cmd", ["extra"]),
            ("Config.Entrypoint", ["other"]), ("Config.User", "0:0"),
            ("Config.WorkingDir", "/"), ("HostConfig.NetworkMode", "bridge"),
            ("HostConfig.Binds", ["mount"]), ("HostConfig.ReadonlyRootfs", False),
            ("HostConfig.Privileged", True), ("HostConfig.CapAdd", ["extra"]),
            ("HostConfig.CapDrop", []), ("HostConfig.SecurityOpt", []),
            ("HostConfig.Memory", 0), ("HostConfig.MemorySwap", -1),
            ("HostConfig.NanoCpus", 0), ("HostConfig.PidsLimit", 0),
            ("HostConfig.LogConfig.Type", "json-file"), ("HostConfig.Tmpfs", {}),
            ("HostConfig.Tmpfs", {"/tmp": "rw,exec,size=1g"}),
            ("HostConfig.RestartPolicy.Name", "always"),
        ):
            item = inspection()
            parent = item
            *parts, last = field.split(".")
            for part in parts:
                parent = parent[part]
            parent[last] = value
            with self.subTest(field=field), self.assertRaisesRegex(AdmissionError, "isolation"):
                runtime._check_container(item, IMAGE)
        for label in inspection()["Config"]["Labels"]:
            item = inspection()
            item["Config"]["Labels"][label] = "drift"
            with self.subTest(label=label), self.assertRaisesRegex(AdmissionError, "isolation"):
                runtime._check_container(item, IMAGE)

    async def test_bad_inspection_stops_before_attach_then_cleans_up(self):
        item = inspection()
        item["HostConfig"]["NetworkMode"] = "bridge"
        evidence = {}
        replies = [CID.encode(), json.dumps([item]).encode(), CID.encode(), b""]
        with (
            patch.object(runtime, "_control", side_effect=replies) as control,
            patch.object(runtime, "_attached") as attach,
            self.assertRaisesRegex(AdmissionError, "isolation"),
        ):
            await runtime.DockerProposalRuntime(IMAGE).run(REQUEST, None, evidence)
        attach.assert_not_awaited()
        self.assertEqual(control.call_args_list[2].args[1:], ("rm", "-f", CID))
        self.assertTrue(evidence["cleanup_confirmed"])

    async def test_cancellation_requires_cleanup_and_preserves_cancellation(self):
        replies = [CID.encode(), json.dumps([inspection()]).encode(), CID.encode(), b""]
        evidence = {}
        with (
            patch.object(runtime, "_control", side_effect=replies),
            patch.object(runtime, "_attached", side_effect=asyncio.CancelledError),
            self.assertRaises(asyncio.CancelledError),
        ):
            await runtime.DockerProposalRuntime(IMAGE).run(REQUEST, None, evidence)
        self.assertTrue(evidence["cleanup_confirmed"])
        self.assertTrue(evidence["termination_confirmed"])

    async def test_post_exit_state_and_removal_are_required_for_success(self):
        for oom, restart, remaining in ((True, 0, b""), (False, 1, b""), (False, 0, CID.encode())):
            end = {
                "Id": CID, "Image": IMAGE, "RestartCount": restart,
                "State": {"Status": "exited", "ExitCode": 0, "OOMKilled": oom},
            }
            replies = [
                CID.encode(), json.dumps([inspection()]).encode(),
                json.dumps([end]).encode(), CID.encode(), remaining,
            ]
            evidence = {}
            expected = "cleanup_unconfirmed" if remaining else "unclean_exit"
            with (
                self.subTest(oom=oom, restart=restart, remaining=remaining),
                patch.object(runtime, "_control", side_effect=replies),
                patch.object(runtime, "_attached") as attach,
                self.assertRaisesRegex(AdmissionError, expected),
            ):
                await runtime.DockerProposalRuntime(IMAGE).run(REQUEST, None, evidence)
            attach.assert_awaited_once()
            self.assertEqual(evidence["cleanup_confirmed"], not remaining)
