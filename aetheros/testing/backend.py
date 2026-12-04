"""A bounded, local Docker backend for one admitted test command.

The trusted host provisions/adopts an immutable image ID and validates the
snapshot before calling this module. No model arguments, Docker environment,
host credentials, arbitrary commands, or unconfined fallback are accepted.
The Docker daemon and kernel remain trusted. Wall-time supervision depends on
the host process: after a host/daemon failure the outcome is UNKNOWN and an
operator must inspect the recorded container identity; it is never restarted.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from typing import Any, Mapping
from uuid import UUID, uuid4

from aetheros.ledger.models import canonical_json
from aetheros.workspaces.files import _open_absolute_directory


BACKEND_VERSION = "aetheros.docker-tests.v1"
COMMAND_ID = "python-unittest"
TEST_ARGV = (
    "/usr/local/bin/python", "-I", "-B", "-u", "-m", "unittest",
    "discover", "-s", "tests", "-t", ".", "-p", "test_*.py",
)
_CONTAINER_CMD = (
    "-i", "PATH=/usr/local/bin:/usr/bin:/bin", "TMPDIR=/tmp", *TEST_ARGV,
)
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_IMAGE = re.compile(r"sha256:[0-9a-f]{64}\Z")
_ENV_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}\Z")
_CONTROL_BYTES = 512 * 1024
_CONTROL_SECONDS = 10.0
_MAX_OUTPUT_BYTES = 1024 * 1024
_STATUSES = frozenset({"passed", "failed", "timed_out", "output_limit", "unknown"})
_REASONS = frozenset({
    "command_completed", "command_failed", "deadline_exceeded", "output_limit_exceeded",
    "create_unconfirmed", "container_configuration_rejected", "start_unconfirmed",
    "container_state_unconfirmed", "cleanup_unconfirmed", "backend_control_failed",
})


class BackendUnavailable(RuntimeError):
    """No test launch was attempted, or the host input/configuration is invalid."""


class _ControlError(RuntimeError):
    pass


def _uuid(value: Any) -> str:
    if type(value) is not str:
        raise ValueError("run_id must be a canonical UUID")
    try:
        valid = str(UUID(value)) == value
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("run_id must be a canonical UUID")
    return value


def _digest(value: Any) -> bool:
    return type(value) is str and _SHA256.fullmatch(value) is not None


def _json(raw: bytes) -> Any:
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate control response field")
            result[key] = value
        return result

    def invalid(_):
        raise ValueError("non-finite control response value")

    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=invalid)
    except (ValueError, UnicodeError):
        raise _ControlError("invalid Docker control response") from None


@dataclass(frozen=True, slots=True)
class TestLimits:
    timeout_seconds: float = 30.0
    output_bytes: int = 64 * 1024
    memory_bytes: int = 256 * 1024 * 1024
    pids: int = 64
    cpus: float = 1.0
    tmpfs_bytes: int = 16 * 1024 * 1024

    def __post_init__(self) -> None:
        for key, low, high in (
            ("output_bytes", 1024, _MAX_OUTPUT_BYTES),
            ("memory_bytes", 64 * 1024 * 1024, 2 * 1024 * 1024 * 1024),
            ("pids", 8, 256),
            ("tmpfs_bytes", 1024 * 1024, 64 * 1024 * 1024),
        ):
            value = getattr(self, key)
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f"{key} must be an integer in [{low}, {high}]")
        for key, low, high in (("timeout_seconds", 1, 300), ("cpus", 0.1, 2)):
            value = getattr(self, key)
            if (
                type(value) not in (int, float) or not math.isfinite(value)
                or not low <= value <= high
            ):
                raise ValueError(f"{key} must be finite and in [{low}, {high}]")
            object.__setattr__(self, key, float(value))

    def to_dict(self) -> dict[str, Any]:
        return {
            "timeout_seconds": self.timeout_seconds, "output_bytes": self.output_bytes,
            "memory_bytes": self.memory_bytes, "pids": self.pids, "cpus": self.cpus,
            "tmpfs_bytes": self.tmpfs_bytes,
        }


@dataclass(frozen=True, slots=True)
class TestBackendResult:
    run_id: str
    status: str
    exit_code: int | None
    stdout: str
    stderr: str
    container_id: str | None
    container_name: str
    image_id: str
    backend_digest: str
    termination_confirmed: bool
    cleanup_confirmed: bool
    reason_code: str
    duration_ms: int
    oom_killed: bool = False

    def __post_init__(self) -> None:
        _uuid(self.run_id)
        if self.status not in _STATUSES or self.reason_code not in _REASONS:
            raise ValueError("invalid test result classification")
        if self.container_name != "aetheros-test-" + self.run_id:
            raise ValueError("test result container does not match run_id")
        if self.container_id is not None and not _digest(self.container_id):
            raise ValueError("invalid container ID")
        if type(self.image_id) is not str or _IMAGE.fullmatch(self.image_id) is None:
            raise ValueError("invalid result image ID")
        if not _digest(self.backend_digest):
            raise ValueError("invalid backend digest")
        if self.exit_code is not None and (
            type(self.exit_code) is not int or not 0 <= self.exit_code <= 255
        ):
            raise ValueError("invalid test exit code")
        if any(type(value) is not bool for value in (
            self.termination_confirmed, self.cleanup_confirmed, self.oom_killed,
        )):
            raise ValueError("result confirmations must be booleans")
        if self.termination_confirmed != (self.exit_code is not None):
            raise ValueError("exit code requires confirmed termination")
        if (self.termination_confirmed or self.cleanup_confirmed) and self.container_id is None:
            raise ValueError("confirmed container facts require its exact ID")
        if type(self.duration_ms) is not int or not 0 <= self.duration_ms <= 3_600_000:
            raise ValueError("invalid test duration")
        if type(self.stdout) is not str or type(self.stderr) is not str:
            raise ValueError("test output must be text")
        # UTF-8 replacement can expand a captured invalid byte to three bytes.
        if len(self.stdout.encode("utf-8")) + len(self.stderr.encode("utf-8")) > 3 * _MAX_OUTPUT_BYTES:
            raise ValueError("test output exceeds global evidence limit")
        if self.status != "unknown" and not (
            self.termination_confirmed and self.cleanup_confirmed
            and self.container_id is not None and self.exit_code is not None
        ):
            raise ValueError("confirmed outcomes require terminal and cleanup evidence")
        reasons = {
            "passed": "command_completed", "failed": "command_failed",
            "timed_out": "deadline_exceeded", "output_limit": "output_limit_exceeded",
        }
        if self.status != "unknown" and self.reason_code != reasons[self.status]:
            raise ValueError("test status and reason disagree")
        if self.status == "passed" and (self.exit_code != 0 or self.oom_killed):
            raise ValueError("passed requires zero exit without OOM")
        if self.status == "failed" and self.exit_code == 0:
            raise ValueError("failed requires nonzero exit")
        if self.status == "unknown" and self.reason_code in reasons.values():
            raise ValueError("unknown must retain an uncertainty reason")

    def to_dict(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in self.__dataclass_fields__}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "TestBackendResult":
        if not isinstance(value, Mapping) or set(value) != set(cls.__dataclass_fields__):
            raise ValueError("invalid test result shape")
        return cls(**dict(value))


@dataclass(frozen=True, slots=True)
class _ProcessResult:
    returncode: int
    stdout: bytes
    stderr: bytes
    timed_out: bool = False
    output_limited: bool = False


@dataclass(frozen=True, slots=True)
class _BackendConfig:
    image_id: str
    command_id: str
    limits: TestLimits
    docker_path: Path
    socket_path: Path


class DockerTestBackend:
    """Local Linux Docker engine; fixed unittest profile, no execution retries.

    A zero command exit is execution evidence, not proof that an untrusted test
    suite is honest or comprehensive. Image admission remains a trusted-host
    responsibility; the image ID, command and bounds are part of the digest.
    """

    def __init__(
        self, image_id: str, *, docker_path: Path | str | None = None,
        socket_path: Path | str = "/var/run/docker.sock",
        limits: TestLimits | None = None, command_id: str = COMMAND_ID,
    ) -> None:
        if type(image_id) is not str or _IMAGE.fullmatch(image_id) is None:
            raise ValueError("only immutable sha256 Docker image IDs are admitted")
        if type(command_id) is not str or command_id != COMMAND_ID:
            raise ValueError("unknown test command profile")
        limits = limits if limits is not None else TestLimits()
        if not isinstance(limits, TestLimits):
            raise TypeError("limits must be TestLimits")
        executable = docker_path or shutil.which("docker", path="/usr/local/bin:/usr/bin:/bin")
        executable_path = Path(executable or "/usr/bin/docker")
        endpoint_path = Path(socket_path)
        for path in (executable_path, endpoint_path):
            if not path.is_absolute() or ".." in path.parts or any(ord(c) < 32 for c in str(path)):
                raise ValueError("Docker executable and Unix socket must be absolute local paths")
        self._config = _BackendConfig(image_id, command_id, limits, executable_path, endpoint_path)

    def __setattr__(self, name: str, value: Any) -> None:
        if name == "_config" and hasattr(self, "_config"):
            raise AttributeError("test backend configuration is immutable; create a new backend")
        super().__setattr__(name, value)

    @property
    def image_id(self) -> str:
        return self._config.image_id

    @property
    def command_id(self) -> str:
        return self._config.command_id

    @property
    def limits(self) -> TestLimits:
        return self._config.limits

    @property
    def docker_path(self) -> Path:
        return self._config.docker_path

    @property
    def socket_path(self) -> Path:
        return self._config.socket_path

    @property
    def descriptor(self) -> dict[str, Any]:
        return {
            "version": BACKEND_VERSION, "backend": "local-linux-docker",
            "image_id": self.image_id, "command_id": self.command_id,
            "argv": list(TEST_ARGV), "entrypoint": "/usr/bin/env",
            "container_cmd": list(_CONTAINER_CMD), "limits": self.limits.to_dict(),
            "docker_path": str(self.docker_path), "socket_path": str(self.socket_path),
            "network": "none", "read_only_root": True, "user": "65534:65534",
            "cap_drop": ["ALL"], "no_new_privileges": True,
            "seccomp": "daemon-builtin", "workspace_access": "read-only",
            "wall_time_supervision": "host-process",
            "control_timeout_seconds": _CONTROL_SECONDS,
            "control_output_bytes": _CONTROL_BYTES,
        }

    @property
    def digest(self) -> str:
        return hashlib.sha256(canonical_json(self.descriptor).encode("utf-8")).hexdigest()

    def _host_preflight(self, snapshot_root: Path) -> None:
        if (
            sys.platform != "linux" or not self.docker_path.is_file()
            or not os.access(self.docker_path, os.X_OK)
        ):
            raise BackendUnavailable("local Docker executable unavailable")
        try:
            if not stat.S_ISSOCK(self.socket_path.stat().st_mode):
                raise BackendUnavailable("Docker endpoint must be a local Unix socket")
            fd = _open_absolute_directory(snapshot_root)
            os.close(fd)
        except OSError:
            raise BackendUnavailable("local Docker socket or snapshot unavailable") from None

    @staticmethod
    def _stop_process(process: subprocess.Popen) -> None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass

    def _process(
        self, args: list[str], directory: str, *, timeout: float, output_bytes: int,
    ) -> _ProcessResult:
        command = [
            str(self.docker_path), "--config", directory,
            "--host", "unix://" + str(self.socket_path), *args,
        ]
        try:
            process = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, cwd=directory,
                env={"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"},
                start_new_session=True,
            )
        except OSError:
            raise _ControlError("Docker control process unavailable") from None
        output = {"stdout": bytearray(), "stderr": bytearray()}
        remaining_bytes = output_bytes
        deadline = time.monotonic() + timeout
        timed_out = limited = False
        assert process.stdout and process.stderr
        try:
            with selectors.DefaultSelector() as selector:
                for label, stream in (("stdout", process.stdout), ("stderr", process.stderr)):
                    os.set_blocking(stream.fileno(), False)
                    selector.register(stream, selectors.EVENT_READ, label)
                while selector.get_map() or process.poll() is None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        timed_out = True
                        break
                    for key, _ in selector.select(min(remaining, 0.05)):
                        chunk = os.read(key.fileobj.fileno(), 8192)
                        if not chunk:
                            selector.unregister(key.fileobj)
                            key.fileobj.close()
                            continue
                        output[key.data].extend(chunk[:remaining_bytes])
                        if len(chunk) > remaining_bytes:
                            limited = True
                            break
                        remaining_bytes -= len(chunk)
                    if limited:
                        break
                if timed_out or limited:
                    self._stop_process(process)
                return _ProcessResult(
                    process.wait(timeout=2), bytes(output["stdout"]), bytes(output["stderr"]),
                    timed_out, limited,
                )
        finally:
            # Also closes detached descendants retaining pipes after leader exit.
            self._stop_process(process)
            for stream in (process.stdout, process.stderr):
                if not stream.closed:
                    stream.close()

    def _control(self, args: list[str], directory: str) -> bytes:
        result = self._process(args, directory, timeout=_CONTROL_SECONDS, output_bytes=_CONTROL_BYTES)
        if result.returncode != 0 or result.timed_out or result.output_limited:
            raise _ControlError("Docker control acknowledgement unavailable")
        return result.stdout

    def _preflight(self, directory: str, name: str) -> tuple[str, ...]:
        info = _json(self._control(["info", "--format", "{{json .}}"], directory))
        if not isinstance(info, dict) or (
            info.get("OSType") != "linux" or info.get("CgroupVersion") != "2"
            or any(info.get(key) is not True for key in (
                "MemoryLimit", "SwapLimit", "CpuCfsQuota", "PidsLimit",
            ))
            or not any(
                isinstance(item, str) and item.startswith("name=seccomp,") and "profile=builtin" in item
                for item in (info.get("SecurityOptions") or [])
            )
        ):
            raise BackendUnavailable("Linux cgroup-v2 limits and default seccomp are required")
        image = _json(self._control(["image", "inspect", self.image_id], directory))
        if (
            not isinstance(image, list) or len(image) != 1 or not isinstance(image[0], dict)
            or image[0].get("Id") != self.image_id or image[0].get("Os") != "linux"
            or not isinstance(image[0].get("Config"), dict)
            or image[0]["Config"].get("Volumes")
        ):
            raise BackendUnavailable("admitted image unavailable or declares implicit volumes")
        image_environment = image[0]["Config"].get("Env") or []
        if not isinstance(image_environment, list) or len(image_environment) > 128:
            raise BackendUnavailable("invalid admitted image environment")
        keys = set()
        for entry in image_environment:
            if type(entry) is not str or "=" not in entry:
                raise BackendUnavailable("invalid admitted image environment")
            key = entry.partition("=")[0]
            if _ENV_KEY.fullmatch(key) is None or key in keys:
                raise BackendUnavailable("ambiguous admitted image environment")
            keys.add(key)
        existing = self._control([
            "container", "ls", "--all", "--quiet", "--no-trunc", "--filter", f"name=^/{name}$",
        ], directory).strip()
        if existing:
            raise BackendUnavailable("run container already exists; adoption/restart is forbidden")
        # Clear image variables before any loader/init/entrypoint runs. env -i
        # alone would be too late for image LD_PRELOAD or the init environment.
        return tuple(sorted(keys | {"PATH"}))

    def _create_command(
        self, run_id: str, root: Path, attempt: str, image_env_keys: tuple[str, ...],
    ) -> list[str]:
        limits = self.limits
        environment = [part for key in image_env_keys for part in ("--env", key + "=")]
        return [
            "container", "create", "--pull=never", "--name", "aetheros-test-" + run_id,
            "--label", "aetheros.run_id=" + run_id, "--label", "aetheros.attempt=" + attempt,
            "--network", "none", "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges=true", "--user", "65534:65534",
            "--pids-limit", str(limits.pids), "--memory", str(limits.memory_bytes),
            "--memory-swap", str(limits.memory_bytes), "--cpus", str(limits.cpus),
            "--ulimit", "nofile=256:256", "--ulimit", "core=0:0",
            "--tmpfs", f"/tmp:rw,noexec,nosuid,nodev,size={limits.tmpfs_bytes},mode=1777",
            "--mount", f"type=bind,source={root},target=/workspace,readonly,bind-recursive=disabled",
            "--workdir", "/workspace", "--entrypoint", "/usr/bin/env", "--no-healthcheck",
            "--init", "--restart", "no", "--log-driver", "none", "--ipc", "none",
            "--cgroupns", "private", *environment, self.image_id, *_CONTAINER_CMD,
        ]

    def _inspect_owned(self, identifier: str, directory: str, run_id: str, attempt: str) -> dict:
        data = _json(self._control(["container", "inspect", identifier], directory))
        if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
            raise _ControlError("unconfirmed container identity")
        item = data[0]
        config = item.get("Config")
        labels = config.get("Labels") if isinstance(config, dict) else None
        if (
            not _digest(item.get("Id")) or item.get("Name") != "/aetheros-test-" + run_id
            or not isinstance(labels, dict) or labels.get("aetheros.run_id") != run_id
            or labels.get("aetheros.attempt") != attempt or item.get("Image") != self.image_id
        ):
            raise _ControlError("container is not owned by this exact attempt")
        return item

    def _validate_container(self, item: dict, root: Path, image_env_keys: tuple[str, ...]) -> None:
        config, host = item.get("Config", {}), item.get("HostConfig", {})
        limits = self.limits
        security = host.get("SecurityOpt") or []
        ulimits = {x.get("Name"): (x.get("Soft"), x.get("Hard")) for x in (host.get("Ulimits") or [])}
        mounts = item.get("Mounts")
        valid_mount = (
            isinstance(mounts, list) and len(mounts) == 1 and isinstance(mounts[0], dict)
            and mounts[0].get("Type") == "bind" and mounts[0].get("Source") == str(root)
            and mounts[0].get("Destination") == "/workspace" and mounts[0].get("RW") is False
            and mounts[0].get("Propagation") in ("rprivate", "private")
        )
        requested_mounts = host.get("Mounts")
        valid_request = (
            isinstance(requested_mounts, list) and len(requested_mounts) == 1
            and requested_mounts[0].get("Type") == "bind"
            and requested_mounts[0].get("Source") == str(root)
            and requested_mounts[0].get("Target") == "/workspace"
            and requested_mounts[0].get("ReadOnly") is True
            and requested_mounts[0].get("BindOptions", {}).get("NonRecursive") is True
        )
        expected_tmpfs = f"rw,noexec,nosuid,nodev,size={limits.tmpfs_bytes},mode=1777"
        if not (
            config.get("User") == "65534:65534" and config.get("WorkingDir") == "/workspace"
            and config.get("Entrypoint") == ["/usr/bin/env"]
            and config.get("Cmd") == list(_CONTAINER_CMD)
            and sorted(config.get("Env") or []) == [key + "=" for key in image_env_keys]
            and config.get("Healthcheck", {}).get("Test") == ["NONE"]
            and not config.get("Volumes") and config.get("Tty") is False
            and config.get("OpenStdin") is False
            and host.get("NetworkMode") == "none" and host.get("ReadonlyRootfs") is True
            and host.get("Privileged") is False and host.get("CapDrop") == ["ALL"]
            and not host.get("CapAdd") and set(security) <= {"no-new-privileges", "no-new-privileges=true"}
            and bool(security)
            and host.get("Memory") == limits.memory_bytes
            and host.get("MemorySwap") == limits.memory_bytes
            and host.get("NanoCpus") == int(limits.cpus * 1_000_000_000)
            and host.get("PidsLimit") == limits.pids and host.get("Init") is True
            and host.get("IpcMode") == "none" and host.get("PidMode") in (None, "")
            and host.get("UTSMode") in (None, "") and host.get("CgroupnsMode") == "private"
            and host.get("RestartPolicy", {}).get("Name") == "no"
            and host.get("LogConfig", {}).get("Type") == "none"
            and host.get("AutoRemove") is False
            and host.get("Tmpfs") == {"/tmp": expected_tmpfs}
            and ulimits == {"nofile": (256, 256), "core": (0, 0)}
            and not any(host.get(key) for key in (
                "Binds", "VolumesFrom", "Devices", "DeviceRequests", "DeviceCgroupRules",
                "GroupAdd", "PortBindings", "PublishAllPorts", "Links",
            ))
            and valid_mount and valid_request
        ):
            raise _ControlError("container configuration differs from admitted restrictions")

    @staticmethod
    def _terminal(item: dict) -> tuple[int, bool] | None:
        state = item.get("State")
        if not isinstance(state, dict) or not (
            state.get("Status") == "exited" and state.get("Running") is False
            and state.get("Paused") is False and state.get("Restarting") is False
            and state.get("Dead") is False and state.get("Pid") == 0
            and type(state.get("ExitCode")) is int and 0 <= state["ExitCode"] <= 255
            and type(state.get("OOMKilled")) is bool
            and isinstance(state.get("StartedAt"), str) and not state["StartedAt"].startswith("0001-")
            and isinstance(state.get("FinishedAt"), str) and not state["FinishedAt"].startswith("0001-")
            and not state.get("Error")
        ):
            return None
        try:
            began = datetime.fromisoformat(state["StartedAt"])
            finished = datetime.fromisoformat(state["FinishedAt"])
            if began.tzinfo is None or finished.tzinfo is None or began.year <= 1 or finished < began:
                return None
        except ValueError:
            return None
        return state["ExitCode"], state["OOMKilled"]

    def _remove(self, identifier: str, directory: str) -> bool:
        try:
            response = self._control(["container", "rm", "--force", "--volumes", identifier], directory)
            if response.decode("ascii").strip() != identifier:
                return False
            remaining = self._control([
                "container", "ls", "--all", "--quiet", "--no-trunc", "--filter", "id=" + identifier,
            ], directory)
            return not remaining.strip()
        except (_ControlError, UnicodeError):
            return False

    def run(self, *, run_id: str, snapshot_root: Path | str) -> TestBackendResult:
        _uuid(run_id)
        root = Path(snapshot_root)
        if (
            not root.is_absolute() or ".." in root.parts or "," in str(root)
            or any(ord(c) < 32 for c in str(root)) or root == Path("/")
        ):
            raise ValueError("snapshot must be an unambiguous absolute directory")
        self._host_preflight(root)
        name, attempt = "aetheros-test-" + run_id, str(uuid4())
        started = time.monotonic()
        identifier = None
        terminal = None
        cleanup = False
        stdout = stderr = b""
        status, reason = "unknown", "create_unconfirmed"
        with tempfile.TemporaryDirectory(prefix="aetheros-docker-control-") as directory:
            try:
                image_env_keys = self._preflight(directory, name)
            except _ControlError:
                raise BackendUnavailable("local Docker preflight could not be confirmed") from None
            try:
                raw = self._control(self._create_command(run_id, root, attempt, image_env_keys), directory)
                identifier = raw.decode("ascii").strip()
                if not _digest(identifier):
                    identifier = None
                    raise _ControlError("unconfirmed create acknowledgement")
                item = self._inspect_owned(identifier, directory, run_id, attempt)
                reason = "container_configuration_rejected"
                self._validate_container(item, root, image_env_keys)
                if item.get("State", {}).get("Status") != "created":
                    raise _ControlError("container was already started")
                reason = "start_unconfirmed"
                execution = self._process(
                    ["container", "start", "--attach", identifier], directory,
                    timeout=self.limits.timeout_seconds, output_bytes=self.limits.output_bytes,
                )
                stdout, stderr = execution.stdout, execution.stderr
                if execution.timed_out or execution.output_limited:
                    # A concurrent natural exit can make kill return nonzero;
                    # only the subsequent inspect supplies termination proof.
                    try:
                        self._control(["container", "kill", "--signal", "KILL", identifier], directory)
                    except _ControlError:
                        pass
                    # Kill acknowledgement can precede observable terminal
                    # state. This bounded wait does not restart the command.
                    try:
                        self._control(["container", "wait", identifier], directory)
                    except _ControlError:
                        pass
                reason = "container_state_unconfirmed"
                item = self._inspect_owned(identifier, directory, run_id, attempt)
                terminal = self._terminal(item)
                if terminal is not None:
                    if execution.timed_out:
                        status, reason = "timed_out", "deadline_exceeded"
                    elif execution.output_limited:
                        status, reason = "output_limit", "output_limit_exceeded"
                    elif execution.returncode != terminal[0]:
                        reason = "start_unconfirmed"
                    elif terminal[0] == 0 and not terminal[1]:
                        status, reason = "passed", "command_completed"
                    elif terminal[0] != 0:
                        status, reason = "failed", "command_failed"
            except (_ControlError, UnicodeError, OSError, subprocess.SubprocessError, ValueError, TypeError):
                status = "unknown"
            finally:
                # A lost create acknowledgement can still leave a stopped
                # container. Only an exact attempt-label match permits cleanup.
                try:
                    owned = self._inspect_owned(identifier or name, directory, run_id, attempt)
                    identifier = owned["Id"]
                    if terminal is None:
                        terminal = self._terminal(owned)
                    cleanup = self._remove(identifier, directory)
                except (_ControlError, OSError, ValueError, TypeError, subprocess.SubprocessError):
                    cleanup = False
            if not cleanup:
                status, reason = "unknown", "cleanup_unconfirmed"
        return TestBackendResult(
            run_id=run_id, status=status, exit_code=terminal[0] if terminal else None,
            stdout=stdout.decode("utf-8", errors="replace"), stderr=stderr.decode("utf-8", errors="replace"),
            container_id=identifier, container_name=name, image_id=self.image_id,
            backend_digest=self.digest, termination_confirmed=terminal is not None,
            cleanup_confirmed=cleanup, reason_code=reason,
            duration_ms=round((time.monotonic() - started) * 1000),
            oom_killed=terminal[1] if terminal else False,
        )
