"""Bounded one-shot transport to a trusted Hermes workspace tool worker.

The host must call ``invoke`` inside DispatchGateway after its permit has been
durably consumed. This internal transport never issues approval, retries a call,
or shares the host ledger with the child. Private pipes are the communication
boundary; a subprocess and a minimal environment are not an OS sandbox.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import re
import selectors
import signal
import subprocess
import tempfile
import time
from typing import Any
from uuid import UUID, uuid4

from aetheros.effects.gateway import Outcome, content_digest
from aetheros.ledger.models import canonical_json
from aetheros.workspaces.files import (
    WORKSPACE_SCHEMA,
    WORKSPACE_REJECTION_CODES,
    WorkspaceEdit,
    WorkspaceSpec,
    validate_workspace_arguments,
)
from aetheros.workspaces.fencing import WorkspaceFenceToken
from .source import EXPECTED_HERMES_SHA

WORKSPACE_PROTOCOL = "aetheros.workspace.v2"
MAX_REQUEST_BYTES = 128 * 1024
MAX_RESPONSE_BYTES = 16 * 1024
MAX_STDERR_BYTES = 8 * 1024
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")


class WorkspaceWorkerError(RuntimeError):
    """The worker did not provide a confirmed, correlated terminal result."""


def parse_protocol_json(raw: bytes) -> Any:
    """Reject duplicate fields and non-JSON numbers rather than silently merging."""
    def object_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate protocol field")
            result[key] = value
        return result

    def invalid_constant(_):
        raise ValueError("non-finite protocol value")

    return json.loads(
        raw.decode("utf-8"), object_pairs_hook=object_pairs, parse_constant=invalid_constant,
    )


def _valid_digest(value: Any) -> bool:
    return isinstance(value, str) and _DIGEST.fullmatch(value) is not None


def classify_workspace_result(result: Any) -> Outcome:
    """Classify only the closed result shapes emitted by the reviewed adapter.

    The client additionally binds successful digests to the original request.
    A generic JSON error or an unrecognized response is never definite failure.
    """
    if not isinstance(result, dict):
        return Outcome.UNKNOWN
    if result.get("status") == "applied" and set(result) == {
        "status", "path", "before_digest", "after_digest", "workspace_digest",
    }:
        if (
            isinstance(result["path"], str) and 0 < len(result["path"]) <= 1024
            and all(_valid_digest(result[name]) for name in (
                "before_digest", "after_digest", "workspace_digest",
            ))
        ):
            return Outcome.SUCCEEDED
    if result.get("status") == "rejected" and set(result) == {
        "status", "code", "workspace_digest",
    }:
        if (
            isinstance(result["code"], str) and result["code"] in WORKSPACE_REJECTION_CODES
            and _valid_digest(result["workspace_digest"])
        ):
            return Outcome.FAILED
    return Outcome.UNKNOWN


@dataclass(frozen=True, slots=True)
class WorkspaceWorkerConfig:
    hermes_root: Path
    python_executable: Path
    workspace: WorkspaceSpec
    timeout_seconds: float = 10.0

    def __post_init__(self) -> None:
        if os.name != "posix":
            raise ValueError("workspace worker currently requires POSIX")
        root = Path(self.hermes_root).expanduser().resolve(strict=True)
        # Preserve a venv's executable symlink. Resolving it to the base binary
        # discards pyvenv.cfg discovery and selects a different dependency set.
        python = Path(self.python_executable).expanduser().absolute()
        if not (root / "tools" / "registry.py").is_file():
            raise ValueError("hermes_root must contain the reviewed registry checkout")
        if not python.is_file():
            raise ValueError("python_executable must be a provisioned interpreter")
        if not isinstance(self.workspace, WorkspaceSpec):
            raise TypeError("workspace must be a host-owned WorkspaceSpec")
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, (int, float))
            or not math.isfinite(self.timeout_seconds)
            or self.timeout_seconds <= 0
        ):
            raise ValueError("timeout_seconds must be positive and finite")
        object.__setattr__(self, "hermes_root", root)
        object.__setattr__(self, "python_executable", python)


class WorkspaceWorkerClient:
    def __init__(
        self, config: WorkspaceWorkerConfig, *, session_id: str | None = None,
    ) -> None:
        self.config = config
        if session_id is None:
            session_id = "registry-worker:" + str(uuid4())
        else:
            # A trusted recovery host may restore a correlation label. The
            # label conveys no approval, capability admission or permit.
            prefix = "registry-worker:"
            if not isinstance(session_id, str) or not session_id.startswith(prefix):
                raise ValueError("invalid restored worker correlation label")
            suffix = session_id[len(prefix):]
            try:
                valid = str(UUID(suffix)) == suffix
            except (ValueError, AttributeError):
                valid = False
            if not valid:
                raise ValueError("invalid restored worker correlation label")
        self._session_id = session_id

    @property
    def session_id(self) -> str:
        """Host correlation label; this is not an AIAgent session-store ID."""
        return self._session_id

    @property
    def workspace(self) -> WorkspaceSpec:
        return self.config.workspace

    def _command(self) -> list[str]:
        return [
            str(self.config.python_executable), "-I", "-B",
            str(Path(__file__).with_name("workspace_worker.py")),
        ]

    @staticmethod
    def _stop(process: subprocess.Popen) -> None:
        # Kill the whole dedicated process group even if its leader has exited,
        # so a child retaining a pipe cannot outlive an interrupted invocation.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass

    def _exchange(
        self, payload: bytes, environment: dict[str, str], directory: str,
        *, heartbeat: Callable[[], None] | None = None,
    ) -> bytes:
        if heartbeat is not None:
            heartbeat()
        process = subprocess.Popen(
            self._command(), cwd=directory, env=environment,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=True,
        )
        output = bytearray()
        stderr_bytes = 0
        sent = 0
        deadline = time.monotonic() + self.config.timeout_seconds
        assert process.stdin and process.stdout and process.stderr
        try:
            with selectors.DefaultSelector() as selector:
                for stream in (process.stdin, process.stdout, process.stderr):
                    os.set_blocking(stream.fileno(), False)
                selector.register(process.stdin, selectors.EVENT_WRITE, "stdin")
                selector.register(process.stdout, selectors.EVENT_READ, "stdout")
                selector.register(process.stderr, selectors.EVENT_READ, "stderr")
                while selector.get_map():
                    if heartbeat is not None:
                        heartbeat()
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise WorkspaceWorkerError("workspace worker timed out")
                    for key, _ in selector.select(min(remaining, 0.1)):
                        stream = key.fileobj
                        if key.data == "stdin":
                            count = os.write(stream.fileno(), payload[sent:sent + 8192])
                            sent += count
                            if sent == len(payload):
                                selector.unregister(stream)
                                stream.close()
                            continue
                        chunk = os.read(stream.fileno(), 8192)
                        if not chunk:
                            selector.unregister(stream)
                            stream.close()
                        elif key.data == "stdout":
                            output.extend(chunk)
                            if len(output) > MAX_RESPONSE_BYTES:
                                raise WorkspaceWorkerError("workspace worker response exceeded limit")
                        else:
                            # Count and discard diagnostics. They may contain
                            # private paths or arbitrary exception text.
                            stderr_bytes += len(chunk)
                            if stderr_bytes > MAX_STDERR_BYTES:
                                raise WorkspaceWorkerError("workspace worker diagnostics exceeded limit")
                # A child can close both output pipes before exiting. Continue
                # renewing/checking ownership while waiting; do not block for
                # the entire transport deadline without a heartbeat.
                while process.poll() is None:
                    if heartbeat is not None:
                        heartbeat()
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise WorkspaceWorkerError("workspace worker timed out")
                    try:
                        process.wait(timeout=min(remaining, 0.1))
                    except subprocess.TimeoutExpired:
                        pass
                if process.returncode != 0:
                    raise WorkspaceWorkerError("workspace worker exited without confirmed success")
            return bytes(output)
        except BaseException:
            self._stop(process)
            raise
        finally:
            for stream in (process.stdin, process.stdout, process.stderr):
                if stream is not None and not stream.closed:
                    stream.close()

    def _validate_response(self, raw: bytes, request: dict[str, Any]) -> dict[str, Any]:
        try:
            response = parse_protocol_json(raw)
        except (UnicodeError, ValueError):
            raise WorkspaceWorkerError("workspace worker emitted invalid protocol data") from None
        keys = {
            "protocol", "request_id", "session_id", "hermes_commit",
            "schema_digest", "arguments_digest", "fence_digest", "result",
        }
        if not isinstance(response, dict) or set(response) != keys:
            raise WorkspaceWorkerError("workspace worker response shape is invalid")
        if (
            any(response[name] != request[name] for name in (
                "protocol", "request_id", "session_id", "schema_digest", "arguments_digest",
                "fence_digest",
            ))
            or response["hermes_commit"] != EXPECTED_HERMES_SHA
        ):
            raise WorkspaceWorkerError("workspace worker response identity does not match")
        result = response["result"]
        if not isinstance(result, dict):
            raise WorkspaceWorkerError("workspace worker result shape is invalid")
        if result.get("workspace_digest") != self.workspace.digest:
            raise WorkspaceWorkerError("workspace worker result scope is unconfirmed")
        if result.get("status") == "applied":
            edit = WorkspaceEdit.from_dict(request["arguments"]["edit"])
            expected = {
                "status": "applied",
                "path": edit.path,
                "before_digest": edit.expected_sha256,
                "after_digest": hashlib.sha256(edit.replacement.encode("utf-8")).hexdigest(),
                "workspace_digest": self.workspace.digest,
            }
            if result != expected:
                raise WorkspaceWorkerError("workspace worker result does not match approved change")
        elif classify_workspace_result(result) is not Outcome.FAILED:
            # A worker uncertainty envelope, a generic error, and malformed
            # evidence all cause the parent's consumed effect to remain UNKNOWN.
            raise WorkspaceWorkerError("workspace worker outcome is unconfirmed")
        return result

    def invoke(
        self, arguments: dict[str, Any], *, fence: WorkspaceFenceToken,
        heartbeat: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        """Invoke once; call only behind the host's durable DispatchGateway."""
        validate_workspace_arguments(arguments)
        arguments = json.loads(canonical_json(arguments))
        if arguments["workspace_digest"] != self.workspace.digest:
            raise WorkspaceWorkerError("workspace action does not match the configured workspace")
        arguments_digest = content_digest(arguments)
        if (
            not isinstance(fence, WorkspaceFenceToken)
            or fence.workspace_digest != self.workspace.digest
            or fence.arguments_digest != arguments_digest
        ):
            raise WorkspaceWorkerError("workspace fence does not match the configured action")
        if heartbeat is not None and not callable(heartbeat):
            raise TypeError("heartbeat must be a trusted host callback")
        request = {
            "protocol": WORKSPACE_PROTOCOL,
            "request_id": str(uuid4()),
            "session_id": self.session_id,
            "hermes_root": str(self.config.hermes_root),
            "workspace": self.workspace.to_dict(),
            "schema_digest": content_digest(WORKSPACE_SCHEMA),
            "arguments_digest": arguments_digest,
            "fence": fence.to_dict(),
            "fence_digest": fence.digest,
            "arguments": arguments,
        }
        payload = canonical_json(request).encode("utf-8") + b"\n"
        if len(payload) > MAX_REQUEST_BYTES:
            raise WorkspaceWorkerError("workspace worker request exceeded limit")
        with tempfile.TemporaryDirectory(prefix="aetheros-workspace-worker-") as temporary:
            environment = {
                "PATH": os.defpath,
                "LANG": "C.UTF-8",
                "LC_ALL": "C.UTF-8",
                "PYTHONIOENCODING": "utf-8",
                "PYTHONUNBUFFERED": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "HERMES_HOME": str(Path(temporary) / "hermes-profile"),
                "XDG_CONFIG_HOME": str(Path(temporary) / "config"),
                "XDG_CACHE_HOME": str(Path(temporary) / "cache"),
                "TMPDIR": temporary,
            }
            try:
                raw = self._exchange(payload, environment, temporary, heartbeat=heartbeat)
                return self._validate_response(raw, request)
            except WorkspaceWorkerError:
                raise
            except Exception:
                raise WorkspaceWorkerError("workspace worker transport failed") from None
