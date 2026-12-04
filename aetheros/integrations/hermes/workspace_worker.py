"""One-shot private-pipe worker for a reviewed Hermes workspace registry tool.

No model, plugin discovery, approval receipt or ledger is loaded here. The
trusted parent consumes authority before launching this process. This worker
is a process boundary, not an OS sandbox for untrusted Python or code execution.
"""

from __future__ import annotations

from contextlib import redirect_stdout
import importlib
import importlib.util
import json
from pathlib import Path
import sys

# -I deliberately removes cwd/script-directory imports. Load only this worker's
# AetherOS package. Adding its entire parent directory would expose the host's
# site-packages to a separately provisioned child interpreter and could shadow
# that runtime's dependencies with incompatible binary packages.
_package_root = Path(__file__).resolve().parents[2]
_package_spec = importlib.util.spec_from_file_location(
    "aetheros", _package_root / "__init__.py",
    submodule_search_locations=[str(_package_root)],
)
if _package_spec is None or _package_spec.loader is None:
    raise RuntimeError("AetherOS worker package could not be loaded")
_package = importlib.util.module_from_spec(_package_spec)
sys.modules["aetheros"] = _package
_package_spec.loader.exec_module(_package)

from aetheros.effects.gateway import content_digest  # noqa: E402
from aetheros.ledger.models import canonical_json  # noqa: E402
from aetheros.workspaces.files import (  # noqa: E402
    WORKSPACE_SCHEMA,
    WORKSPACE_TOOL_NAME,
    ScopedWorkspace,
    WorkspaceSpec,
    validate_workspace_arguments,
)
from aetheros.workspaces.fencing import WorkspaceFenceToken  # noqa: E402
from aetheros.integrations.hermes.source import verify_hermes_checkout  # noqa: E402
from aetheros.integrations.hermes.workspace_client import (  # noqa: E402
    MAX_REQUEST_BYTES,
    MAX_RESPONSE_BYTES,
    WORKSPACE_PROTOCOL,
    parse_protocol_json,
)


def main() -> int:
    protocol_stdout = sys.stdout
    try:
        raw = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
        if len(raw) > MAX_REQUEST_BYTES:
            raise ValueError("request limit")
        request = parse_protocol_json(raw)
        expected_keys = {
            "protocol", "request_id", "session_id", "hermes_root", "workspace",
            "schema_digest", "arguments_digest", "arguments", "fence", "fence_digest",
        }
        if not isinstance(request, dict) or set(request) != expected_keys:
            raise ValueError("request shape")
        if request["protocol"] != WORKSPACE_PROTOCOL:
            raise ValueError("protocol")
        for name in ("request_id", "session_id"):
            if not isinstance(request[name], str) or not 1 <= len(request[name]) <= 256:
                raise ValueError("identity")
        validate_workspace_arguments(request["arguments"])
        if (
            request["schema_digest"] != content_digest(WORKSPACE_SCHEMA)
            or request["arguments_digest"] != content_digest(request["arguments"])
        ):
            raise ValueError("request binding")
        spec = WorkspaceSpec.from_dict(request["workspace"])
        if request["arguments"]["workspace_digest"] != spec.digest:
            raise ValueError("workspace binding")
        fence = WorkspaceFenceToken.from_dict(request["fence"])
        if (
            fence.digest != request["fence_digest"]
            or fence.workspace_digest != spec.digest
            or fence.arguments_digest != request["arguments_digest"]
        ):
            raise ValueError("fence binding")
        hermes_root = Path(request["hermes_root"]).resolve(strict=True)
        sha = verify_hermes_checkout(hermes_root)
        sys.path.insert(0, str(hermes_root))
        with redirect_stdout(sys.stderr):
            module = importlib.import_module("tools.registry")
            if Path(module.__file__).resolve() != hermes_root / "tools" / "registry.py":
                raise ValueError("registry origin")
            registry = module.ToolRegistry()
            workspace = ScopedWorkspace(spec)

            def handler(arguments):
                try:
                    # Catch uncertainty before ToolRegistry can normalize/log
                    # exceptions and import the wider model/plugin stack.
                    result = workspace.apply(arguments, fence=fence)
                    return canonical_json(result)
                except BaseException:
                    return canonical_json({"status": "unknown", "code": "workspace_unconfirmed"})

            registry.register(
                name=WORKSPACE_TOOL_NAME,
                toolset="aetheros",
                schema=WORKSPACE_SCHEMA,
                handler=handler,
            )
            result = registry.dispatch(WORKSPACE_TOOL_NAME, request["arguments"])
            if not isinstance(result, str):
                raise ValueError("registry result")
            result = json.loads(result)
            if "run_agent" in sys.modules or "model_tools" in sys.modules:
                raise ValueError("unsupported runtime imports")
        response = {
            "protocol": WORKSPACE_PROTOCOL,
            "request_id": request["request_id"],
            "session_id": request["session_id"],
            "hermes_commit": sha,
            "schema_digest": request["schema_digest"],
            "arguments_digest": request["arguments_digest"],
            "fence_digest": request["fence_digest"],
            "result": result,
        }
        encoded = canonical_json(response) + "\n"
        if len(encoded.encode("utf-8")) > MAX_RESPONSE_BYTES:
            raise ValueError("response limit")
        protocol_stdout.write(encoded)
        protocol_stdout.flush()
        return 0
    except BaseException:
        # No raw path, source contents, exception message or traceback escapes.
        protocol_stdout.write('{"error":"workspace_worker_unconfirmed"}\n')
        protocol_stdout.flush()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
