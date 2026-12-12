"""Legacy Hermes facade for trusted local tests with a synthetic provider.

Per-turn environment and process-group controls are not an OS sandbox. This
adapter does not admit proposal workloads or meter external provider traffic.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import sys
import tempfile
from types import MappingProxyType
from typing import Protocol

from aetheros.harness.schema import HarnessSpec
from .worker import MAX_REQUEST_BYTES, MAX_RESPONSE_BYTES, SESSION_PATTERN
from .workspace_client import parse_protocol_json

MAX_STDOUT_BYTES = 128 * 1024
MAX_STDERR_BYTES = 128 * 1024


class HermesRuntimeError(RuntimeError):
    """Hermes returned a definite runtime/turn failure."""


class HermesExecutionUnknown(HermesRuntimeError):
    """A Hermes turn started but its terminal result could not be confirmed."""


class HermesProtocolError(HermesExecutionUnknown):
    """The isolated worker violated the protocol after execution may have started."""


@dataclass(frozen=True, slots=True)
class ModelRoute:
    """An operator-approved mapping from a Harness route name to Hermes settings."""

    provider: str
    model: str
    base_url: str

    def __post_init__(self) -> None:
        for value in (self.provider, self.model):
            if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,256}", value):
                raise ValueError("an explicit provider and model are required")
        if not isinstance(self.base_url, str):
            raise ValueError("an explicit base_url is required")
        match = re.fullmatch(r"http://127[.]0[.]0[.]1:([1-9][0-9]{0,4})/v1", self.base_url)
        if not match or int(match[1]) > 65535:
            raise ValueError("legacy adapter requires a loopback provider at an explicit port")


@dataclass(frozen=True, slots=True)
class HermesRuntimeConfig:
    hermes_root: Path
    python_executable: Path = field(default_factory=lambda: Path(sys.executable))
    hermes_home: Path | None = None
    model_routes: Mapping[str, ModelRoute] = field(default_factory=dict)
    timeout_seconds: float = 300.0
    max_iterations: int = 1
    max_tokens: int = 1024

    def __post_init__(self) -> None:
        root = Path(self.hermes_root).expanduser().resolve()
        # Resolving the venv executable symlink would select the base Python and
        # silently lose the configured Hermes dependency environment.
        python = Path(self.python_executable).expanduser().absolute()
        home = Path(self.hermes_home).expanduser().resolve() if self.hermes_home else None
        if not root.is_dir() or not (root / "run_agent.py").is_file():
            raise ValueError("hermes_root must point to a Hermes checkout containing run_agent.py")
        if not python.is_file():
            raise ValueError("python_executable must point to an existing interpreter")
        if os.name != "posix":
            raise ValueError("Hermes process groups require POSIX")
        if home is not None and not home.is_dir():
            raise ValueError("hermes_home must be an existing parent for private profiles")
        if (
            type(self.timeout_seconds) not in (int, float)
            or not 0 < self.timeout_seconds <= 3600
        ):
            raise ValueError("timeout_seconds must be in (0, 3600]")
        if type(self.max_iterations) is not int or not 1 <= self.max_iterations <= 12:
            raise ValueError("max_iterations must be in [1, 12]")
        if type(self.max_tokens) is not int or not 1 <= self.max_tokens <= 65536:
            raise ValueError("max_tokens must be in [1, 65536]")
        routes = dict(self.model_routes)
        if not routes or any(not isinstance(name, str) or not name.strip() for name in routes):
            raise ValueError("at least one non-empty approved model route is required")
        if any(not isinstance(route, ModelRoute) for route in routes.values()):
            raise TypeError("model_routes values must be ModelRoute instances")
        object.__setattr__(self, "hermes_root", root)
        object.__setattr__(self, "python_executable", python)
        object.__setattr__(self, "hermes_home", home)
        object.__setattr__(self, "model_routes", MappingProxyType(routes))


@dataclass(frozen=True, slots=True)
class HermesRunRequest:
    task_id: str
    execution_id: str
    user_id: str
    goal: str
    harness: HarnessSpec

    def __post_init__(self) -> None:
        for name in ("task_id", "execution_id", "user_id", "goal"):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} must be non-empty")
        if len(self.harness.system_prompt.encode("utf-8")) > 100_000:
            raise ValueError("Harness system_prompt exceeds the 100 KB runtime limit")


@dataclass(frozen=True, slots=True)
class HermesRunResult:
    session_id: str
    final_response: str
    model: str | None
    response_digest: str

    @classmethod
    def from_response(
        cls, *, session_id: str, final_response: str, model: str | None
    ) -> "HermesRunResult":
        if not session_id.strip():
            raise ValueError("Hermes returned an empty session_id")
        if not isinstance(final_response, str):
            raise TypeError("Hermes final_response must be a string")
        digest = hashlib.sha256(final_response.encode("utf-8")).hexdigest()
        return cls(session_id, final_response, model, digest)


class HermesRuntime(Protocol):
    async def run_task(
        self,
        request: HermesRunRequest,
        *,
        on_session_started: Callable[[str], None] | None = None,
    ) -> HermesRunResult:
        """Run one task and report the Hermes session ID as soon as it exists."""
        ...


class HermesRuntimeAdapter:
    """Run a trusted checkout with an explicit local model route and no credentials."""

    def __init__(self, config: HermesRuntimeConfig) -> None:
        self.config = config
        self.worker_path = Path(__file__).with_name("worker.py")

    async def run_task(
        self,
        request: HermesRunRequest,
        *,
        on_session_started: Callable[[str], None] | None = None,
    ) -> HermesRunResult:
        route = self.config.model_routes.get(request.harness.model_route)
        if route is None:
            raise HermesRuntimeError("Harness requested an unapproved model route")
        # The pinned facade also checks the source root for a project .env.
        if os.path.lexists(self.config.hermes_root / ".env"):
            raise HermesRuntimeError("legacy checkout must not contain a project .env")
        payload = {
            "execution_id": request.execution_id,
            "user_id": request.user_id,
            "goal": request.goal,
            "system_prompt": request.harness.system_prompt,
            "provider": route.provider,
            "model": route.model,
            "base_url": route.base_url,
            "max_iterations": self.config.max_iterations,
            "max_tokens": self.config.max_tokens,
        }
        if any(isinstance(v, str) and len(v) > MAX_REQUEST_BYTES for v in payload.values()):
            raise HermesRuntimeError("Hermes request exceeded limit")
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if len(data) > MAX_REQUEST_BYTES:
            raise HermesRuntimeError("Hermes request exceeded limit")

        with tempfile.TemporaryDirectory(dir=self.config.hermes_home, prefix="aetheros-turn-") as home:
            profile = Path(home) / "hermes"
            profile.mkdir(mode=0o700)
            # Pin a fixture context window to avoid local server discovery and
            # avoid an implicit streaming transport on the loopback endpoint.
            settings = {
                "model": {
                    "default": route.model, "provider": route.provider,
                    "base_url": route.base_url, "context_length": 65536, "streaming": False,
                },
                "agent": {"api_max_retries": 1},
            }
            (profile / "config.yaml").write_text(json.dumps(settings), encoding="utf-8")
            env = {
                "PATH": os.defpath,
                "LANG": "C.UTF-8",
                "LC_ALL": "C.UTF-8",
                "HOME": home,
                "TMPDIR": home,
                "HERMES_HOME": str(profile),
                "XDG_CONFIG_HOME": str(Path(home) / "config"),
                "XDG_CACHE_HOME": str(Path(home) / "cache"),
            }
            process = await asyncio.create_subprocess_exec(
                str(self.config.python_executable), "-I", "-B", "-u", str(self.worker_path),
                cwd=str(self.config.hermes_root), env=env, start_new_session=True,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=MAX_STDOUT_BYTES,
            )
            assert process.stdin and process.stdout and process.stderr
            tasks = [
                asyncio.create_task(self._write(process.stdin, data)),
                asyncio.create_task(self._read_stdout(process.stdout, route, on_session_started)),
                asyncio.create_task(self._read_stderr(process.stderr)),
                asyncio.create_task(process.wait()),
            ]
            try:
                # Apply one deadline across stdin backpressure, both output streams and exit.
                async with asyncio.timeout(self.config.timeout_seconds):
                    _, result, _, return_code = await asyncio.gather(*tasks)
            except TimeoutError:
                raise HermesExecutionUnknown("Hermes worker timed out") from None
            except OSError:
                raise HermesExecutionUnknown("Hermes transport failed") from None
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                group_killed = await self._terminate(process)
            if return_code != 0 or group_killed:
                raise HermesExecutionUnknown("Hermes process group did not exit cleanly")
            if result["interrupted"]:
                raise HermesExecutionUnknown("Hermes turn was interrupted")
            if result["failed"]:
                raise HermesRuntimeError("Hermes reported a failed turn")
            return HermesRunResult.from_response(
                session_id=result["session_id"],
                final_response=result["final_response"],
                model=result["model"],
            )

    @staticmethod
    async def _write(stream: asyncio.StreamWriter, data: bytes) -> None:
        stream.write(data)
        await stream.drain()
        stream.close()
        await stream.wait_closed()

    @staticmethod
    async def _read_stderr(stream: asyncio.StreamReader) -> None:
        # Diagnostics may contain private data. Discard each bounded chunk.
        size = 0
        while chunk := await stream.read(8192):
            size += len(chunk)
            if size > MAX_STDERR_BYTES:
                raise HermesProtocolError("Hermes diagnostics exceeded limit")

    @staticmethod
    async def _read_stdout(
        stream: asyncio.StreamReader, route: ModelRoute, callback: Callable[[str], None] | None,
    ) -> dict:
        size = 0
        session_id = None
        result = None
        while True:
            try:
                line = await stream.readline()
                if not line:
                    break
                size += len(line)
                if size > MAX_STDOUT_BYTES or not line.endswith(b"\n"):
                    raise ValueError
                event = parse_protocol_json(line)
            except (ValueError, RecursionError):
                raise HermesProtocolError("invalid or oversized Hermes event") from None
            if result is not None or not isinstance(event, dict):
                raise HermesProtocolError("unexpected Hermes event")
            if event.get("type") == "error":
                if (
                    session_id is None
                    and set(event) == {"type", "error_type", "outcome_unknown"}
                    and event["error_type"] == "InvalidRequest"
                    and event["outcome_unknown"] is False
                ):
                    raise HermesRuntimeError("Hermes worker rejected the request")
                raise HermesExecutionUnknown("Hermes runtime failed without a confirmed result")
            if session_id is None:
                session_id = event.get("session_id")
                if (
                    set(event) != {"type", "session_id"}
                    or event["type"] != "session_started"
                    or not isinstance(session_id, str)
                    or not SESSION_PATTERN.fullmatch(session_id)
                ):
                    raise HermesProtocolError("invalid Hermes session event")
                if callback is not None:
                    callback(session_id)
                continue
            if (
                set(event) != {
                    "type", "session_id", "final_response", "failed", "interrupted",
                    "provider", "model", "base_url",
                }
                or event["type"] != "result"
                or event["session_id"] != session_id
                or event["provider"] != route.provider
                or event["model"] != route.model
                or event["base_url"] != route.base_url
                or type(event["failed"]) is not bool
                or type(event["interrupted"]) is not bool
                or not isinstance(event["final_response"], str)
            ):
                raise HermesProtocolError("invalid or uncorrelated Hermes result")
            try:
                if len(event["final_response"].encode("utf-8")) > MAX_RESPONSE_BYTES:
                    raise ValueError
            except ValueError:
                raise HermesProtocolError("invalid or oversized Hermes response") from None
            result = event
        if result is None:
            raise HermesExecutionUnknown("Hermes worker exited without a terminal result")
        return result

    @staticmethod
    async def _terminate(process: asyncio.subprocess.Process) -> bool:
        # A group leader may already have exited while descendants hold the pipes.
        try:
            os.killpg(process.pid, signal.SIGKILL)
            group_killed = True
        except ProcessLookupError:
            group_killed = False
        except OSError:
            raise HermesExecutionUnknown("Hermes process group shutdown failed") from None
        if process.stdin:
            process.stdin.close()

        async def discard(stream: asyncio.StreamReader) -> None:
            # A paused reader can otherwise keep asyncio's process.wait() pending.
            while await stream.read(8192):
                pass

        try:
            async with asyncio.timeout(2):
                assert process.stdout and process.stderr
                await asyncio.gather(discard(process.stdout), discard(process.stderr), process.wait())
        except (TimeoutError, OSError):
            raise HermesExecutionUnknown("Hermes shutdown could not be confirmed") from None
        return group_killed
