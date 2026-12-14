"""One no-mount Linux container per proposal. Trusted local Docker daemon."""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
import re
import subprocess
import tempfile
from uuid import uuid4

from aetheros.ledger.models import canonical_json

from .completion import AdmissionError, OneCompletion
from .source import EXPECTED_HERMES_SHA
from .worker import SESSION_PATTERN
from .workspace_client import parse_protocol_json

LOCK = "3501084a326b186971ee09b03a202a6972019dff89dc127bf8506153d05c9b11"
MAX_OUTPUT = 256 * 1024
DOCKER_ENV = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}


def _command(profile, *args):
    return ["/usr/bin/docker", "--host=unix:///var/run/docker.sock", "--config", profile, *args]


def _control(profile, *args):
    # Docker control plane only. Never capture untrusted container logs here.
    proc = subprocess.run(_command(profile, *args), env=DOCKER_ENV, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=8)
    if proc.returncode or len(proc.stdout) > 131072:
        raise AdmissionError("docker_control")
    return proc.stdout.strip()


def bridge_digest():
    root = Path(__file__).parent
    return hashlib.sha256((root / "worker.py").read_bytes() +
                          (root / "proposal_bridge.py").read_bytes()).hexdigest()


def _check_container(item, image_id):
    config, host = item["Config"], item["HostConfig"]
    labels = config["Labels"]
    if not (
        item["Image"] == image_id and item["State"]["Status"] == "created"
        and labels.get("io.aetheros.hermes") == EXPECTED_HERMES_SHA
        and labels.get("io.aetheros.lock") == LOCK
        and labels.get("io.aetheros.bridge") == bridge_digest()
        and config["Entrypoint"] == ["/opt/python/bin/python", "-IB", "/opt/bridge/proposal_bridge.py"]
        and not config["Cmd"] and config["WorkingDir"] == "/opt/hermes"
        and config["User"] == "65532:65532" and not item["Mounts"] and not host["Binds"]
        and host["NetworkMode"] == "none" and host["ReadonlyRootfs"]
        and not host["Privileged"] and not host["CapAdd"] and host["CapDrop"] == ["ALL"]
        and "no-new-privileges" in host["SecurityOpt"]
        and host["PidsLimit"] == 64 and host["Memory"] == host["MemorySwap"] == 1024**3
        and host["NanoCpus"] == 2_000_000_000 and host["LogConfig"]["Type"] == "none"
        and host["Tmpfs"] == {"/tmp": "rw,nosuid,noexec,nodev,size=64m,mode=1777"} and host["RestartPolicy"]["Name"] == "no"
    ):
        raise AdmissionError("isolation_mismatch")


async def _bounded_stderr(stream):
    total = 0
    while chunk := await stream.read(8192):
        total += len(chunk)
        if total > MAX_OUTPUT:
            raise AdmissionError("stderr_limit")
    return total


async def _exchange(proc, request, broker, evidence):
    total = 0

    async def send(value):
        packet = canonical_json(value).encode() + b"\n"
        if len(packet) > MAX_OUTPUT:
            raise AdmissionError("input_budget")
        proc.stdin.write(packet)
        await proc.stdin.drain()

    async def receive(kind):
        nonlocal total
        try:
            raw = await proc.stdout.readline()
            data = parse_protocol_json(raw)
        except (ValueError, RecursionError):
            raise AdmissionError("stdout_protocol") from None
        total += len(raw)
        if total > MAX_OUTPUT or not raw.endswith(b"\n"):
            raise AdmissionError("stdout_protocol")
        if type(data) is not dict or data.get("type") != kind:
            raise AdmissionError("runtime_protocol")
        return data

    await send(request)
    start = await receive("session_started")
    session = start.get("session_id")
    if (set(start) != {"type", "session_id"} or not isinstance(session, str)
            or not SESSION_PATTERN.fullmatch(session)):
        raise AdmissionError("session_mismatch")
    evidence["session_sha256"] = hashlib.sha256(session.encode()).hexdigest()
    await send(await broker.exchange(await receive("completion_request")))
    proc.stdin.close()
    result = await receive("result")
    if not (
        set(result) == {"type", "session_id", "final_response", "failed", "interrupted",
                        "provider", "model", "base_url", "requests", "python", "denied_metadata",
                        "plugins", "plugin_digest"}
        and result.get("session_id") == session and result.get("model") == request["model"]
        and result.get("provider") == "custom" and result.get("python") == "3.14.9"
        and type(result.get("base_url")) is str
        and re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}/v1", result.get("base_url", ""))
        and int(result["base_url"].split(":")[-1].split("/")[0]) <= 65535
        and result.get("failed") is False and result.get("interrupted") is False
        and result.get("final_response") == broker.content
        and type(result.get("requests")) is int and result["requests"] == 1
        and all(type(result.get(k)) is int and 0 <= result[k] < 4096
                for k in ("denied_metadata", "plugins"))
        and type(result.get("plugin_digest")) is str
        and re.fullmatch("[0-9a-f]{64}", result.get("plugin_digest", ""))
    ):
        raise AdmissionError("uncorrelated_result")
    if await proc.stdout.read(1) or await proc.wait() != 0:
        raise AdmissionError("unclean_exit")
    evidence.update({k: result[k] for k in
                     ("python", "requests", "denied_metadata", "plugins", "plugin_digest")})
    evidence["stdout_bytes"] = total


async def _attached(profile, cid, request, broker, evidence):
    proc = await asyncio.create_subprocess_exec(
        *_command(profile, "start", "--attach", "--interactive", cid),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, env=DOCKER_ENV, limit=MAX_OUTPUT,
    )
    exchange = asyncio.create_task(_exchange(proc, request, broker, evidence))
    errors = asyncio.create_task(_bounded_stderr(proc.stderr))
    try:
        _, evidence["stderr_bytes"] = await asyncio.gather(exchange, errors)
    finally:
        for child in (exchange, errors):
            child.cancel()
        await asyncio.gather(exchange, errors, return_exceptions=True)
        if proc.returncode is None:
            try:
                proc.kill()  # command-line client only, container cleanup is mandatory below
            except ProcessLookupError:
                pass
            # An undrained pipe can otherwise hold asyncio.Process.wait open.
            async def discard(stream):
                while await stream.read(8192):
                    pass

            async with asyncio.timeout(3):
                await asyncio.gather(discard(proc.stdout), discard(proc.stderr), proc.wait())


class DockerProposalRuntime:
    """Image selection is trusted-host policy. Labels detect drift, not forgery."""

    def __init__(self, image_id: str):
        if not re.fullmatch("sha256:[0-9a-f]{64}", image_id):
            raise ValueError("expected a local image ID")
        self.image_id = image_id

    async def run(self, request: dict, broker: OneCompletion, evidence: dict) -> None:
        name = "aetheros-proposal-" + uuid4().hex
        evidence.update(termination_confirmed=False, cleanup_confirmed=False)
        with tempfile.TemporaryDirectory() as profile:
            cid = _control(
                profile, "create", "--interactive", "--pull=never", "--name", name,
                "--network=none", "--read-only", "--user=65532:65532",
                "--security-opt=no-new-privileges", "--cap-drop=ALL", "--log-driver=none",
                "--pids-limit=64", "--memory=1g", "--memory-swap=1g", "--cpus=2",
                "--tmpfs=/tmp:rw,nosuid,noexec,nodev,size=64m,mode=1777", self.image_id,
            ).decode("ascii")
            if not re.fullmatch("[0-9a-f]{64}", cid):
                raise AdmissionError("container_identity")
            try:
                item, = parse_protocol_json(_control(profile, "container", "inspect", cid))
                _check_container(item, self.image_id)
                await _attached(profile, cid, request, broker, evidence)
                state, = parse_protocol_json(_control(profile, "container", "inspect", cid))
                if (state["State"]["Status"] != "exited" or state["State"]["ExitCode"] != 0
                        or state["State"]["OOMKilled"] or state["RestartCount"]):
                    raise AdmissionError("unclean_exit")
                evidence["termination_confirmed"] = True
            finally:
                removed = _control(profile, "rm", "-f", cid)
                if removed != cid.encode() or _control(profile, "ps", "-aq", "--filter", "id=" + cid):
                    raise AdmissionError("cleanup_unconfirmed")
                evidence.update(termination_confirmed=True, cleanup_confirmed=True)
