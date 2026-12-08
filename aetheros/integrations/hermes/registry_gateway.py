"""Narrow compatibility adapter for host-owned synchronous Hermes registry tools.

The trusted host explicitly binds a reviewed tool and supplies each approved
action. Direct registry/plugin calls without that host grant are refused by the
wrapped handler. The wrapper runs *inside* ToolRegistry.dispatch, before Hermes
normalizes exceptions, so uncertainty is recorded before returning an error.

This is NOT a complete Hermes runtime fence. Native inline tools, direct MCP,
connectors, delegate launch, plugins executing Python, and host background
features have other paths. The public AetherOS worker keeps all toolsets off.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextvars import ContextVar
from datetime import datetime
import inspect
import json
from typing import Any

from aetheros.capabilities.registry import CapabilityAdmissionError, CapabilityRegistry
from aetheros.effects.coordinator import EffectTransitionError
from aetheros.effects.gateway import (
    DispatchDenied,
    DispatchGateway,
    DispatchOutcomeUnknown,
    DispatchPermit,
    Outcome,
    PreparedDispatch,
    ToolIdentity,
    content_digest,
)
from aetheros.ledger import ConcurrentAppendError, LedgerIntegrityError
from aetheros.ledger.models import canonical_json


def _error(*, unknown: bool = False) -> str:
    # No caller-controlled exception, arguments, grant or credentials are echoed.
    return json.dumps({
        "error": (
            "AetherOS cannot confirm the tool outcome; do not retry without reconciliation."
            if unknown else "AetherOS denied this tool dispatch."
        ),
        "aetheros_code": "outcome_unknown" if unknown else "dispatch_denied",
        "outcome_uncertain": unknown,
    }, separators=(",", ":"))


class HermesRegistryGateway:
    """Bind one reviewed host-owned tool without importing Hermes in the host.

    Only synchronous ``aetheros_*`` registry tools with argument-only handlers
    are supported in this slice. The host supplies a non-mutating argument
    validator and outcome classifier. No builtin discovery, upstream patch,
    model loop, implicit approval or generic JSON-schema validator is added.

    Registry, capability and handler configuration must be installed/frozen by
    one trusted host before concurrent calls. This is not an isolation boundary
    against arbitrary Python or concurrent malicious registry mutation.
    """

    def __init__(
        self,
        *,
        registry: Any,
        gateway: DispatchGateway,
        capabilities: CapabilityRegistry,
        tool_name: str,
        plugin_id: str,
        validate_arguments: Callable[[dict[str, Any]], None],
        classify_result: Callable[[Any], Outcome],
    ) -> None:
        if not tool_name.startswith("aetheros_"):
            raise ValueError("only explicitly registered aetheros_* tools are supported")
        if not callable(validate_arguments) or not callable(classify_result):
            raise TypeError("a reviewed argument validator and outcome classifier are required")
        self.registry = registry
        self.gateway = gateway
        self.capabilities = capabilities
        self.tool_name = tool_name
        self.plugin_id = plugin_id
        self._validate_arguments = validate_arguments
        self._classify_result = classify_result
        self._profile = gateway.scope.profile_id
        if capabilities.durable and capabilities.store is not gateway.effects.store:
            raise ValueError("durable capabilities must use the dispatch Ledger connection")
        self._admission = capabilities.admission_snapshot(
            gateway.scope.hermes_session_id, plugin_id, owner_id=gateway.scope.approver_id,
        )
        self._pin = self._admission.pin
        if self._admission.binding_digest is not None:
            self.gateway = gateway.with_admission(
                self._admission.binding_digest, self._admission_heads,
            )
        self._entry = registry.get_entry(tool_name, scope=self._profile)
        if self._entry is None or self._entry.is_async:
            raise ValueError("a registered synchronous Hermes tool is required")
        if self._entry.toolset != "aetheros":
            raise ValueError("tool must belong to the host-owned aetheros toolset")
        self._original = self._entry.handler
        if not callable(self._original) or any(
            check(target)
            for target in (self._original, getattr(self._original, "__call__", None))
            for check in (
                inspect.iscoroutinefunction, inspect.isasyncgenfunction,
                inspect.isgeneratorfunction,
            )
        ):
            raise ValueError("handler must be an eager synchronous callable")
        if getattr(self._entry, "dynamic_schema_overrides", None) is not None:
            raise ValueError("dynamic schemas require a separate reviewed adapter")
        if getattr(self._original, "_aetheros_guarded", False):
            raise ValueError("tool already has an AetherOS binding")
        self._tool = ToolIdentity(
            tool_name, content_digest(self._entry.schema), self._pin.manifest_digest,
        )
        self._active: ContextVar[tuple[PreparedDispatch, DispatchPermit] | None] = ContextVar(
            f"aetheros_dispatch_{id(self)}", default=None,
        )
        self._closed = False

        def guarded(arguments: dict[str, Any], **kwargs: Any) -> Any:
            grant = self._active.get()
            if grant is None or kwargs:
                return _error()
            action, permit = grant
            # Even recursive calls to the same tool need their own explicit
            # host dispatch. Child threads lacking context get no authority.
            token = self._active.set(None)
            try:
                self._check_binding()
                self._check_action(action)
                if canonical_json(arguments) != canonical_json(action.arguments):
                    raise DispatchDenied("handler arguments changed after approval")
                self._validate(action.copy_arguments())
                return self.gateway.dispatch(
                    action, permit, self._original, classify_result=self._classify_result,
                )
            except DispatchOutcomeUnknown:
                return _error(unknown=True)
            except (
                DispatchDenied, EffectTransitionError, ConcurrentAppendError,
                CapabilityAdmissionError, LedgerIntegrityError, TypeError, ValueError,
            ):
                return _error()
            except Exception:
                # A storage/read failure before gateway dispatch may occur after
                # a durable consume. Never advertise a definite no-effect result.
                return _error(unknown=True)
            finally:
                self._active.reset(token)

        guarded._aetheros_guarded = True
        self._wrapper = guarded
        self._entry.handler = self._wrapper

    def _validate(self, arguments: dict[str, Any]) -> None:
        before = canonical_json(arguments)
        result = self._validate_arguments(arguments)
        if result is not None or canonical_json(arguments) != before:
            raise ValueError("argument validator must validate without rewriting the action")

    def _check_binding(self) -> None:
        if self._closed:
            raise DispatchDenied("tool binding is closed")
        entry = self.registry.get_entry(self.tool_name, scope=self._profile)
        if (
            entry is not self._entry
            or entry.handler is not self._wrapper
            or entry.name != self.tool_name
            or entry.is_async
            or getattr(entry, "dynamic_schema_overrides", None) is not None
            or entry.toolset != "aetheros"
            or content_digest(entry.schema) != self._tool.schema_digest
        ):
            raise DispatchDenied("tool implementation or schema changed; review is required")
        self._admission_heads()

    def _admission_heads(self):
        current = self.capabilities.admission_snapshot(
            self.gateway.scope.hermes_session_id, self.plugin_id,
            owner_id=self.gateway.scope.approver_id,
        )
        if current.pin != self._pin or current.binding_digest != self._admission.binding_digest:
            raise DispatchDenied("capability pin changed; review is required")
        return current.expected_heads

    def _check_action(self, action: PreparedDispatch) -> None:
        if (
            action.tool != self._tool or action.scope != self.gateway.scope
            or action.admission_digest != self._admission.binding_digest
        ):
            raise DispatchDenied("action is not bound to this tool and host scope")

    def prepare(
        self,
        arguments: Mapping[str, Any],
        *,
        expires_at: datetime,
        effect_id: str | None = None,
    ) -> PreparedDispatch:
        self._check_binding()
        copy = json.loads(canonical_json(arguments))
        if not isinstance(copy, dict):
            raise TypeError("tool arguments must be an object")
        self._validate(copy)
        return self.gateway.prepare(
            self._tool, copy, expires_at=expires_at, effect_id=effect_id,
        )

    def issue_permit(self, action: PreparedDispatch, approval) -> DispatchPermit:
        """Issue through this binding's gateway, including durable admission."""
        self._check_binding()
        self._check_action(action)
        return self.gateway.issue_permit(action, approval)

    def dispatch(self, action: PreparedDispatch, permit: DispatchPermit) -> Any:
        """Call Hermes' real registry, with authority unavailable to model data.

        Preflight errors are returned in the same JSON-string error envelope as
        handler denials; result success is assessed only inside the wrapper.
        """
        try:
            self._check_binding()
            self._check_action(action)
            self._validate(action.copy_arguments())
        except (DispatchDenied, CapabilityAdmissionError, TypeError, ValueError):
            return _error()
        token = self._active.set((action, permit))
        try:
            return self.registry.dispatch(
                self.tool_name, action.copy_arguments(), scope=self._profile,
            )
        finally:
            self._active.reset(token)

    def close(self) -> None:
        """Disable this binding; leave a denial wrapper in the registry.

        Shutdown must never restore an unguarded raw handler. Reopening requires
        explicit host registration and review in a fresh registry/worker.
        """
        self._closed = True
