#!/usr/bin/env python3
"""Offline interoperability probe against the exact Hermes registry source pin.

Only the registry and its dispatch dependencies are imported (including the
pinned minimal YAML dependency). This does not initialize AIAgent, discover
plugins/MCP servers, or call a model/provider.
The synthetic handler changes an in-memory list; all approvals are host-owned
test fixtures. Passing is evidence for this narrow registration/dispatch seam,
not for live built-in tools or the complete Hermes test suite.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_HERMES_SHA = "f7e2898aaefc8f967dbf7345e3999a65672fe60e"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def verify_checkout(root: Path) -> str:
    """Refuse another commit or edited source before importing any Hermes code."""
    require((root / "tools" / "registry.py").is_file(), "Hermes registry checkout is missing")
    sha = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--verify", "HEAD"],
        check=True, text=True, capture_output=True,
    ).stdout.strip()
    require(sha == EXPECTED_HERMES_SHA, "Hermes checkout does not match the reviewed pin")
    changes = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"],
        check=True, text=True, capture_output=True,
    ).stdout
    require(not changes, "Hermes checkout must be clean before the compatibility probe")
    return sha


def run_probe(hermes_root: Path) -> dict:
    sha = verify_checkout(hermes_root)
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(hermes_root))

    from aetheros.capabilities import CapabilityManifest, CapabilityRegistry
    from aetheros.effects import EffectCoordinator, EffectStatus
    from aetheros.effects.gateway import DispatchGateway, DispatchScope, Outcome
    from aetheros.integrations.hermes.registry_gateway import HermesRegistryGateway
    from aetheros.ledger import SQLiteEventStore
    from aetheros.security.approval import ApprovalRequest, decide

    checks: list[str] = []
    original_home = os.environ.get("HERMES_HOME")
    with tempfile.TemporaryDirectory(prefix="aetheros-registry-probe-") as temporary:
        os.environ["HERMES_HOME"] = str(Path(temporary) / "hermes-profile")
        try:
            module = importlib.import_module("tools.registry")
            require(
                Path(module.__file__).resolve() == hermes_root / "tools" / "registry.py",
                "Imported registry did not come from the reviewed Hermes checkout",
            )
            checks.append("exact_pin_and_registry_module")
            registry = module.ToolRegistry()
            calls: list[str] = []
            success_result = json.dumps({"ok": True, "result": "synthetic effect recorded"})
            uncertain_result = json.dumps({"error": "synthetic unconfirmed response"})

            def handler(arguments):
                calls.append(arguments["mode"])
                if arguments["mode"] == "raise":
                    raise RuntimeError("synthetic exception after the in-memory effect")
                if arguments["mode"] == "uncertain_error":
                    return uncertain_result
                return success_result

            def classify_result(value):
                return Outcome.SUCCEEDED if value == success_result else Outcome.UNKNOWN

            def validate_arguments(arguments):
                if (type(arguments) is not dict or set(arguments) != {"mode"}
                        or type(arguments["mode"]) is not str
                        or arguments["mode"] not in {"success", "raise", "uncertain_error"}):
                    raise ValueError("Probe mode must be one of the three declared strings")

            tool_name = "aetheros_probe_effect"
            registry.register(
                name=tool_name,
                toolset="aetheros",
                schema={
                    "name": tool_name,
                    "description": "Synthetic offline effect used only by the compatibility probe.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "mode": {
                                "type": "string",
                                "enum": ["success", "raise", "uncertain_error"],
                            },
                        },
                        "required": ["mode"],
                        "additionalProperties": False,
                    },
                },
                handler=handler,
            )
            scope = DispatchScope(
                principal_id="probe-principal",
                approver_id="probe-owner",
                task_id="probe-task",
                execution_id="probe-execution",
                hermes_session_id="probe-session",
                profile_id=os.environ["HERMES_HOME"],
                harness_digest="0" * 64,
                origin="registry",
            )
            capabilities = CapabilityRegistry()
            manifest = CapabilityManifest("probe", "1")
            capability_approval = decide(
                ApprovalRequest("probe-capability", scope.approver_id, f"sha256:{manifest.digest}"),
                actor_id=scope.approver_id, action_digest=f"sha256:{manifest.digest}", approve=True,
            )
            capabilities.review(manifest, approval=capability_approval)
            capabilities.pin(scope.hermes_session_id, manifest)

            with SQLiteEventStore(Path(temporary) / "ledger.sqlite") as store:
                gateway = DispatchGateway(store, scope)
                effects = EffectCoordinator(store)
                binding = HermesRegistryGateway(
                    registry=registry,
                    gateway=gateway,
                    capabilities=capabilities,
                    tool_name=tool_name,
                    plugin_id="probe",
                    classify_result=classify_result,
                    validate_arguments=validate_arguments,
                )

                def approved(mode: str):
                    action = binding.prepare(
                        {"mode": mode},
                        expires_at=datetime.now(timezone.utc) + timedelta(minutes=1),
                    )
                    approval = decide(
                        ApprovalRequest(f"approval-{action.effect_id}", scope.approver_id,
                                        action.action_digest),
                        actor_id=scope.approver_id, action_digest=action.action_digest, approve=True,
                    )
                    return action, gateway.issue_permit(action, approval)

                def require_error(value, message: str, *, unknown: bool = False):
                    require(isinstance(value, str), message)
                    payload = json.loads(value)
                    require(isinstance(payload, dict) and bool(payload.get("error")), message)
                    if unknown:
                        require(payload.get("outcome_uncertain") is True, message)

                try:
                    require_error(
                        registry.dispatch(tool_name, {"mode": "success"}),
                        "Direct registry dispatch must fail without a host grant",
                    )
                    require(not calls, "Ungranted direct dispatch executed the handler")
                    checks.append("direct_registry_without_grant_denied")

                    entry = registry.get_entry(tool_name, scope=scope.profile_id)
                    require_error(
                        entry.handler({"mode": "success"}),
                        "Direct wrapped handler must fail without a host grant",
                    )
                    require(not calls, "Ungranted direct handler invocation caused an effect")
                    checks.append("direct_wrapped_handler_without_grant_denied")

                    rejected = registry.dispatch(tool_name, {"mode": "success", "extra": True})
                    require_error(rejected, "Hermes closed-schema unknown argument was not refused")
                    require("not a parameter" in rejected, "Probe missed Hermes argument validation")
                    require(not calls, "Invalid arguments reached the handler")
                    checks.append("real_registry_closed_schema_validation")

                    require_error(registry.dispatch("aetheros_missing_tool", {}),
                                  "Hermes unknown-tool dispatch was not refused")
                    require(not calls, "Unknown tool caused an effect")
                    checks.append("real_registry_unknown_tool_refused")

                    action, permit = approved("success")
                    require(binding.dispatch(action, permit) == success_result,
                            "Confirmed Hermes result was not preserved")
                    require(calls == ["success"], "Approved handler did not run exactly once")
                    require(effects.get(action.stream_id, action.effect_id).status
                            is EffectStatus.SUCCEEDED, "Success was not durably settled")
                    checks.append("approved_dispatch_result_and_durable_settlement")

                    require_error(binding.dispatch(action, permit), "Consumed permit was replayed")
                    require(calls == ["success"], "Replay invoked the handler twice")
                    checks.append("consumed_permit_replay_denied")

                    action, permit = approved("raise")
                    require_error(binding.dispatch(action, permit),
                                  "Handler exception did not produce an unknown result", unknown=True)
                    require(effects.get(action.stream_id, action.effect_id).status
                            is EffectStatus.UNKNOWN, "Exception after dispatch was not UNKNOWN")
                    require_error(binding.dispatch(action, permit), "UNKNOWN exception was replayed")
                    require(calls == ["success", "raise"], "Exception replay invoked the handler")
                    checks.append("handler_exception_unknown_without_replay")

                    action, permit = approved("uncertain_error")
                    require_error(binding.dispatch(action, permit),
                                  "Unconfirmed error result was treated as confirmed", unknown=True)
                    require(effects.get(action.stream_id, action.effect_id).status
                            is EffectStatus.UNKNOWN, "Unconfirmed returned error was not UNKNOWN")
                    require(calls == ["success", "raise", "uncertain_error"],
                            "Unconfirmed response changed handler invocation count")
                    checks.append("returned_error_not_assumed_definite_failure")

                    action, permit = approved("success")
                    original_description = entry.schema["description"]
                    entry.schema["description"] = "Changed after approval"
                    try:
                        require_error(binding.dispatch(action, permit), "Schema drift was not denied")
                        require(effects.get(action.stream_id, action.effect_id).status
                                is EffectStatus.PERMITTED, "Schema drift consumed the permit")
                    finally:
                        entry.schema["description"] = original_description
                    require(calls == ["success", "raise", "uncertain_error"],
                            "Schema drift reached the handler")
                    checks.append("schema_drift_denied_before_dispatch")

                    require("model_tools" not in sys.modules and "run_agent" not in sys.modules,
                            "Probe unexpectedly imported the model/runtime stack")
                    checks.append("model_and_plugin_discovery_stack_not_loaded")
                finally:
                    binding.close()
                require_error(registry.dispatch(tool_name, {"mode": "success"}),
                              "Closing the binding restored an unguarded handler")
                require(calls == ["success", "raise", "uncertain_error"],
                        "Closed binding allowed another handler invocation")
                checks.append("closed_binding_remains_denied")
        finally:
            if original_home is None:
                os.environ.pop("HERMES_HOME", None)
            else:
                os.environ["HERMES_HOME"] = original_home

    return {
        "status": "passed",
        "hermes_commit": sha,
        "python_version": sys.version.split()[0],
        "scope": "offline synchronous host-owned registry tool",
        "checks_passed": len(checks),
        "checks": checks,
        "synthetic_handler_invocations": len(calls),
        "live_provider_calls": 0,
        "full_hermes_suite_run": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hermes-root", type=Path, default=ROOT / "vendor" / "hermes")
    parser.add_argument("--output", type=Path, help="Optional JSON report destination")
    arguments = parser.parse_args()
    try:
        report = run_probe(arguments.hermes_root.expanduser().resolve())
    except Exception as exc:
        report = {"status": "failed", "error_type": type(exc).__name__, "error": str(exc)}
    serialized = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if arguments.output:
        arguments.output.parent.mkdir(parents=True, exist_ok=True)
        arguments.output.write_text(serialized, encoding="utf-8")
    print(serialized, end="")
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
