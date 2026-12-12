"""A dedicated, no-mount container per public snapshot, with bounded duplex IO."""

from contextlib import contextmanager
import os
import re
import select
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

from aetheros.integrations.hermes.proposal_runtime import (
    DOCKER_ENV, LOCK, _command, _control, bridge_digest,
)
from aetheros.integrations.hermes.source import EXPECTED_HERMES_SHA
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.retrieval.protocol import MAX_CALLS, MAX_FRAME, pack, unpack
from scripts.ci.build_retrieval import ENTRY, source_digest

TMPFS = "rw,nosuid,noexec,nodev,size=64m,mode=1777"


def verify_container(item, image_id):
    """Image ID is operator policy. Labels additionally detect stale source."""
    config, host = item["Config"], item["HostConfig"]
    labels = config.get("Labels") or {}
    if not (
        item.get("Image") == image_id and item["State"]["Status"] == "created"
        and labels.get("io.aetheros.retrieval") == source_digest()
        and labels.get("io.aetheros.hermes") == EXPECTED_HERMES_SHA
        and labels.get("io.aetheros.lock") == LOCK
        and labels.get("io.aetheros.bridge") == bridge_digest()
        and config["Entrypoint"] == ENTRY and not config["Cmd"]
        and config["WorkingDir"] == "/tmp" and config["User"] == "65532:65532"
        and not item["Mounts"] and not host["Binds"]
        and host["NetworkMode"] == "none" and host["ReadonlyRootfs"]
        and not host["Privileged"] and not host["CapAdd"] and host["CapDrop"] == ["ALL"]
        and "no-new-privileges" in host["SecurityOpt"]
        and host["PidsLimit"] == 64 and host["Memory"] == host["MemorySwap"] == 1024**3
        and host["NanoCpus"] == 2_000_000_000 and host["LogConfig"]["Type"] == "none"
        and host["Tmpfs"] == {"/tmp": TMPFS} and host["RestartPolicy"]["Name"] == "no"
    ):
        raise ValueError("unexpected container configuration")


def exchange(writer, reader, packet, cancel, timeout):
    """Wait on pipes with one deadline including writes. Abandon session on error."""
    deadline = monotonic() + timeout
    outgoing = memoryview(pack(packet) + b"\n")
    if len(outgoing) > MAX_FRAME:
        raise ValueError("request too large")
    os.set_blocking(writer.fileno(), False)
    os.set_blocking(reader.fileno(), False)
    incoming = bytearray()
    while True:
        if cancel.is_set():
            raise InterruptedError
        left = deadline - monotonic()
        if left <= 0:
            raise TimeoutError
        ready, writable, _ = select.select([reader], [writer] if outgoing else [], [], min(left, .05))
        if cancel.is_set():
            raise InterruptedError
        if monotonic() >= deadline:
            raise TimeoutError
        if ready:
            data = os.read(reader.fileno(), MAX_FRAME + 1)
            if outgoing or not data or len(incoming) + len(data) > MAX_FRAME:
                raise ValueError("unexpected peer output")
            incoming.extend(data)
            if b"\n" in incoming:
                if incoming.count(b"\n") != 1 or not incoming.endswith(b"\n"):
                    raise ValueError("trailing peer data")
                return unpack(bytes(incoming))
        if writable:
            outgoing = outgoing[os.write(writer.fileno(), outgoing):]


class _Client:
    def __init__(self, process, image_id, cancel):
        self.process, self.image_id, self.cancel = process, image_id, cancel
        self.seq = 0

    def rpc(self, packet, timeout=5):
        return exchange(self.process.stdin, self.process.stdout, packet, self.cancel, timeout)

    def call(self, name, args):
        self.seq += 1
        if self.seq > MAX_CALLS:
            raise ValueError("session exhausted")
        reply = self.rpc({"seq": self.seq, "name": name, "arguments": args})
        if (set(reply) != {"seq", "result"} or type(reply["seq"]) is not int
                or reply["seq"] != self.seq or type(reply["result"]) is not dict):
            raise ValueError("response mismatch")
        return reply["result"]


@contextmanager
def connect(image_id, files, target, revision, cancel):
    if not re.fullmatch("sha256:[a-f0-9]{64}", image_id):
        raise ValueError("use an immutable local image ID")
    if cancel.is_set():
        raise InterruptedError
    with TemporaryDirectory() as profile:
        name = "aetheros-retrieval-" + uuid4().hex
        label = "io.aetheros.run=" + name
        try:
            cid = _control(
                profile, "create", "--interactive", "--pull=never", "--name", name,
                "--label", label, "--network=none", "--read-only", "--user=65532:65532",
                "--security-opt=no-new-privileges", "--cap-drop=ALL", "--log-driver=none",
                "--pids-limit=64", "--memory=1g", "--memory-swap=1g", "--cpus=2",
                "--tmpfs=/tmp:" + TMPFS, image_id,
            ).decode("ascii")
            if not re.fullmatch("[a-f0-9]{64}", cid):
                raise ValueError("unexpected container identity")
        except BaseException:
            # A lost create acknowledgement must never lead to a second create.
            found = _control(profile, "ps", "-aq", "--no-trunc", "--filter", "name=^/" + name + "$",
                             "--filter", "label=" + label).decode("ascii")
            if not re.fullmatch("[a-f0-9]{64}", found):
                raise RuntimeError("container creation unconfirmed") from None
            _remove(profile, found)
            raise
        try:
            item, = parse_protocol_json(_control(profile, "container", "inspect", cid))
            verify_container(item, image_id)
            with subprocess.Popen(
                _command(profile, "start", "--attach", "--interactive", cid),
                env=DOCKER_ENV, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, bufsize=0,
            ) as process:
                try:
                    client = _Client(process, image_id, cancel)
                    if client.rpc({"files": files, "target": target}, 20) != {"ready": revision}:
                        raise ValueError("wrong snapshot")
                    yield client
                    if pack(client.rpc({"close": True})) != pack({"closed": True}):
                        raise ValueError("unconfirmed shutdown")
                    process.stdin.close()
                    if process.wait(timeout=4) or process.stdout.read(1):
                        raise ValueError("unclean exit")
                finally:
                    if process.poll() is None:
                        process.kill()
            item, = parse_protocol_json(_control(profile, "container", "inspect", cid))
            state = item["State"]
            if (state["Status"] != "exited" or state["ExitCode"] or state["OOMKilled"]
                    or item["RestartCount"]):
                raise ValueError("unconfirmed container exit")
        finally:
            _remove(profile, cid)


def _remove(profile, cid):
    removed = _control(profile, "rm", "-f", cid)
    if removed != cid.encode() or _control(profile, "ps", "-aq", "--filter", "id=" + cid):
        raise RuntimeError("cleanup unconfirmed")
