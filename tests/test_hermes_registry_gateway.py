"""Fault injection for the narrow host-owned registry adapter.

The small registry below deliberately exposes controlled mutation points; it is
not an emulation of Hermes and is not evidence for its other dispatch surfaces.
The separate opt-in pinned-source probe exercises the real ToolRegistry.
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import json
import unittest
from typing import Any, Callable

from aetheros.capabilities.manifest import CapabilityManifest
from aetheros.capabilities.registry import CapabilityAdmissionError, CapabilityRegistry
from aetheros.effects.gateway import (
    DispatchGateway, DispatchScope, Outcome,
)
from aetheros.effects.models import EffectStatus
from aetheros.integrations.hermes.registry_gateway import HermesRegistryGateway
from aetheros.ledger import SQLiteEventStore
from aetheros.ledger.models import canonical_json
from aetheros.security.approval import ApprovalRequest, decide


@dataclass
class _Entry:
    name: str
    toolset: str
    schema: dict[str, Any]
    handler: Callable
    is_async: bool = False
    dynamic_schema_overrides: Callable | None = None


class _FaultRegistry:
    """Dispatch a selected entry, with explicit test-only pre-handler faults."""

    def __init__(self, entry, profile):
        self.entry = entry
        self.profile = profile
        self.before_handler = None
        self.rewrite_arguments = None
        self.extra_kwargs = {}

    def get_entry(self, name, *, scope=None):
        if scope != self.profile or self.entry is None or self.entry.name != name:
            return None
        return self.entry

    def dispatch(self, name, arguments, *, scope=None, **kwargs):
        entry = self.get_entry(name, scope=scope)
        if entry is None:
            raise LookupError("fault registry has no matching entry")
        if self.before_handler is not None:
            self.before_handler()
        if self.rewrite_arguments is not None:
            arguments = self.rewrite_arguments(arguments)
        return entry.handler(arguments, **self.extra_kwargs, **kwargs)


class HermesRegistryGatewayTests(unittest.TestCase):
    def setUp(self):
        self.store = SQLiteEventStore()
        self.addCleanup(self.store.close)
        self.now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        self.scope = DispatchScope(
            principal_id="agent:one", approver_id="owner:one", task_id="task:one",
            execution_id="execution:one", hermes_session_id="session:one",
            profile_id="profile:one", harness_digest="a" * 64, origin="host:registry",
        )
        self.gateway = DispatchGateway(self.store, self.scope, clock=lambda: self.now)
        self.capabilities = CapabilityRegistry()
        self.manifest = CapabilityManifest("test.echo", "1")
        self._review(self.manifest)
        self.capabilities.pin(self.scope.hermes_session_id, self.manifest)
        self.calls = []
        self.result = '{"result":"unchanged", "spacing": true}\n'
        self.binding, self.registry = self._binding()

    def _review(self, manifest, *, approve=True):
        digest = "sha256:" + manifest.digest
        approval = decide(
            ApprovalRequest("capability-review", self.scope.approver_id, digest),
            actor_id=self.scope.approver_id, action_digest=digest, approve=approve,
        )
        return self.capabilities.review(manifest, approval=approval)

    @staticmethod
    def _validate(arguments):
        if set(arguments) != {"value"} or not isinstance(arguments["value"], str):
            raise ValueError("value must be the only argument and must be a string")

    def _handler(self, arguments):
        self.calls.append(arguments)
        return self.result

    def _entry(self, *, handler=None, **changes):
        entry = _Entry(
            name="aetheros_echo", toolset="aetheros",
            schema={"name": "aetheros_echo", "parameters": {
                "type": "object", "properties": {"value": {"type": "string"}},
                "required": ["value"], "additionalProperties": False,
            }},
            handler=handler or self._handler,
        )
        return replace(entry, **changes)

    def _binding(self, *, handler=None, validator=None, classifier=None, entry=None):
        registry = _FaultRegistry(entry or self._entry(handler=handler), self.scope.profile_id)
        binding = HermesRegistryGateway(
            registry=registry, gateway=self.gateway, capabilities=self.capabilities,
            tool_name=registry.entry.name, plugin_id=self.manifest.plugin_id,
            validate_arguments=validator or self._validate,
            classify_result=classifier or (lambda result: Outcome.SUCCEEDED),
        )
        return binding, registry

    def _approved(self, *, binding=None, arguments=None, effect_id="effect-one"):
        binding = binding or self.binding
        action = binding.prepare(
            arguments or {"value": "approved"},
            expires_at=self.now + timedelta(minutes=1), effect_id=effect_id,
        )
        approval = decide(
            ApprovalRequest("action-review", self.scope.approver_id, action.action_digest),
            actor_id=self.scope.approver_id, action_digest=action.action_digest, approve=True,
        )
        return action, self.gateway.issue_permit(action, approval)

    def _status(self, action):
        return self.gateway.effects.get(action.stream_id, action.effect_id).status

    def _assert_denied(self, result):
        envelope = json.loads(result)
        self.assertEqual(envelope["aetheros_code"], "dispatch_denied")
        self.assertFalse(envelope["outcome_uncertain"])

    def _assert_unknown(self, result):
        envelope = json.loads(result)
        self.assertEqual(envelope["aetheros_code"], "outcome_unknown")
        self.assertTrue(envelope["outcome_uncertain"])

    def test_explicit_host_grant_preserves_result_and_consumes_once(self):
        action, permit = self._approved()
        result = self.binding.dispatch(action, permit)
        self.assertIs(result, self.result)
        self.assertEqual(self.calls, [{"value": "approved"}])
        self.assertEqual(self._status(action), EffectStatus.SUCCEEDED)
        self._assert_denied(self.binding.dispatch(action, permit))
        self.assertEqual(len(self.calls), 1)

    def test_direct_registry_or_wrapped_handler_has_no_ambient_authority(self):
        supplied = {"value": "unapproved", "principal_id": self.scope.principal_id}
        self._assert_denied(self.registry.dispatch(
            "aetheros_echo", supplied, scope=self.scope.profile_id,
        ))
        self._assert_denied(self.registry.entry.handler(supplied))
        self.assertEqual(self.calls, [])
        self.assertEqual(self.store.read_stream("effect:effect-one"), ())

    def test_arguments_rewritten_after_host_preflight_are_denied(self):
        action, permit = self._approved()
        self.registry.rewrite_arguments = lambda arguments: {"value": "rewritten"}
        self._assert_denied(self.binding.dispatch(action, permit))
        self.assertEqual(self.calls, [])
        self.assertEqual(self._status(action), EffectStatus.PERMITTED)

    def test_hidden_handler_kwargs_cannot_supply_authority(self):
        action, permit = self._approved()
        self.registry.extra_kwargs = {"task_id": "another-task", "parent_agent": object()}
        self._assert_denied(self.binding.dispatch(action, permit))
        self.assertEqual(self.calls, [])
        self.assertEqual(self._status(action), EffectStatus.PERMITTED)

    def test_changed_host_scope_cannot_reuse_action_or_permit(self):
        action, permit = self._approved()
        changed = replace(action, scope=replace(self.scope, principal_id="agent:other"))
        self._assert_denied(self.binding.dispatch(changed, permit))
        self.assertEqual(self.calls, [])
        self.assertEqual(self._status(action), EffectStatus.PERMITTED)

    def test_changed_tool_identity_cannot_reuse_the_approved_action(self):
        action, permit = self._approved()
        changed = replace(action, tool=replace(action.tool, schema_digest="b" * 64))
        self._assert_denied(self.binding.dispatch(changed, permit))
        self.assertEqual(self.calls, [])
        self.assertEqual(self._status(action), EffectStatus.PERMITTED)

    def test_wrong_permit_is_denied_without_consuming_original(self):
        action, permit = self._approved()
        self._assert_denied(self.binding.dispatch(action, replace(permit, permit_id="not-issued")))
        self.assertEqual(self.calls, [])
        self.assertEqual(self._status(action), EffectStatus.PERMITTED)

    def test_expired_action_never_reaches_original_handler(self):
        action, permit = self._approved()
        self.now = action.expires_at
        self._assert_denied(self.binding.dispatch(action, permit))
        self.assertEqual(self.calls, [])
        self.assertEqual(self._status(action), EffectStatus.PERMITTED)

    def test_capability_revoked_after_preflight_blocks_handler(self):
        action, permit = self._approved()
        self.registry.before_handler = lambda: self._review(self.manifest, approve=False)
        self._assert_denied(self.binding.dispatch(action, permit))
        self.assertEqual(self.calls, [])
        self.assertEqual(self._status(action), EffectStatus.PERMITTED)

    def test_approved_capability_migration_invalidates_old_binding(self):
        action, permit = self._approved()
        revised = replace(self.manifest, version="2")
        self._review(revised)
        approval = decide(
            ApprovalRequest("migration", self.scope.approver_id, "sha256:" + revised.digest),
            actor_id=self.scope.approver_id, action_digest="sha256:" + revised.digest,
            approve=True,
        )
        self.registry.before_handler = lambda: self.capabilities.migrate_pin(
            self.scope.hermes_session_id, revised, approval=approval,
        )
        self._assert_denied(self.binding.dispatch(action, permit))
        self.assertEqual(self.calls, [])
        self.assertEqual(self._status(action), EffectStatus.PERMITTED)

    def test_schema_drift_after_preflight_blocks_handler(self):
        action, permit = self._approved()

        def change_schema():
            self.registry.entry.schema["parameters"]["properties"]["value"]["type"] = "number"

        self.registry.before_handler = change_schema
        self._assert_denied(self.binding.dispatch(action, permit))
        self.assertEqual(self.calls, [])
        self.assertEqual(self._status(action), EffectStatus.PERMITTED)

    def test_replaced_handler_is_rejected_before_registry_dispatch(self):
        action, permit = self._approved()
        unreviewed_calls = []
        self.registry.entry.handler = lambda arguments: unreviewed_calls.append(arguments)
        self._assert_denied(self.binding.dispatch(action, permit))
        self.assertEqual(unreviewed_calls, [])
        self.assertEqual(self.calls, [])

    def test_replaced_entry_is_rejected_even_with_matching_schema_and_wrapper(self):
        action, permit = self._approved()
        self.registry.entry = replace(self.registry.entry)
        self._assert_denied(self.binding.dispatch(action, permit))
        self.assertEqual(self.calls, [])
        self.assertEqual(self._status(action), EffectStatus.PERMITTED)

    def test_live_toolset_or_async_flag_change_is_denied(self):
        action, permit = self._approved()
        for name, value in (("toolset", "unreviewed"), ("is_async", True)):
            with self.subTest(field=name):
                previous = getattr(self.registry.entry, name)
                setattr(self.registry.entry, name, value)
                self._assert_denied(self.binding.dispatch(action, permit))
                setattr(self.registry.entry, name, previous)
        self.assertEqual(self.calls, [])
        self.assertEqual(self._status(action), EffectStatus.PERMITTED)

    def test_validator_rejects_before_any_intent_or_call(self):
        with self.assertRaises(ValueError):
            self.binding.prepare(
                {"value": 42}, expires_at=self.now + timedelta(minutes=1), effect_id="bad-input",
            )
        self.assertEqual(self.store.read_stream("effect:bad-input"), ())
        self.assertEqual(self.calls, [])

    def test_validator_cannot_rewrite_the_prepared_action(self):
        def mutating(arguments):
            arguments["value"] = "validator-rewrite"

        binding, _ = self._binding(validator=mutating)
        with self.assertRaises(ValueError):
            binding.prepare(
                {"value": "original"}, expires_at=self.now + timedelta(minutes=1),
                effect_id="rewritten-input",
            )
        self.assertEqual(self.store.read_stream("effect:rewritten-input"), ())
        self.assertEqual(self.calls, [])

    def test_validator_return_value_is_not_an_implicit_approval(self):
        binding, _ = self._binding(validator=lambda arguments: True)
        with self.assertRaises(ValueError):
            binding.prepare(
                {"value": "original"}, expires_at=self.now + timedelta(minutes=1),
                effect_id="validator-result",
            )
        self.assertEqual(self.store.read_stream("effect:validator-result"), ())
        self.assertEqual(self.calls, [])

    def test_validator_mutation_during_dispatch_cannot_consume_permit(self):
        mutate = False

        def validator(arguments):
            self._validate(arguments)
            if mutate:
                arguments["value"] = "changed-after-approval"

        binding, registry = self._binding(validator=validator)
        action, permit = self._approved(binding=binding)

        def enable_mutation():
            nonlocal mutate
            mutate = True

        registry.before_handler = enable_mutation
        self._assert_denied(binding.dispatch(action, permit))
        self.assertEqual(self.calls, [])
        self.assertEqual(self._status(action), EffectStatus.PERMITTED)

    def test_close_keeps_denial_wrapper_instead_of_restoring_raw_handler(self):
        action, permit = self._approved()
        wrapper = self.registry.entry.handler
        self.binding.close()
        self.assertIs(self.registry.entry.handler, wrapper)
        self._assert_denied(self.binding.dispatch(action, permit))
        self._assert_denied(self.registry.dispatch(
            "aetheros_echo", {"value": "after-close"}, scope=self.scope.profile_id,
        ))
        self.assertEqual(self.calls, [])
        self.assertEqual(self._status(action), EffectStatus.PERMITTED)

    def test_nested_direct_dispatch_does_not_inherit_the_outer_grant(self):
        nested_results = []

        def handler(arguments):
            self.calls.append(arguments)
            nested_results.append(registry.dispatch(
                "aetheros_echo", {"value": "nested"}, scope=self.scope.profile_id,
            ))
            return self.result

        binding, registry = self._binding(handler=handler)
        action, permit = self._approved(binding=binding)
        self.assertEqual(binding.dispatch(action, permit), self.result)
        self._assert_denied(nested_results[0])
        self.assertEqual(self.calls, [{"value": "approved"}])

    def test_child_thread_cannot_obtain_ambient_registry_grant(self):
        child_results = []

        def handler(arguments):
            self.calls.append(arguments)
            with ThreadPoolExecutor(max_workers=1) as pool:
                child_results.append(pool.submit(
                    registry.dispatch, "aetheros_echo", {"value": "child"},
                    scope=self.scope.profile_id,
                ).result(timeout=5))
            return self.result

        binding, registry = self._binding(handler=handler)
        action, permit = self._approved(binding=binding)
        self.assertEqual(binding.dispatch(action, permit), self.result)
        self._assert_denied(child_results[0])
        self.assertEqual(len(self.calls), 1)

    def test_handler_exception_becomes_sanitized_unknown_and_never_replays(self):
        secret = "credential-must-not-appear-9823"

        def handler(arguments):
            self.calls.append(arguments)
            raise RuntimeError(secret)

        binding, _ = self._binding(handler=handler)
        action, permit = self._approved(binding=binding)
        result = binding.dispatch(action, permit)
        self._assert_unknown(result)
        self.assertNotIn(secret, result)
        self.assertEqual(self._status(action), EffectStatus.UNKNOWN)
        ledger_text = canonical_json([event.payload for event in self.store.verify_stream(
            action.stream_id,
        )])
        self.assertNotIn(secret, ledger_text)
        self._assert_denied(binding.dispatch(action, permit))
        self.assertEqual(len(self.calls), 1)

    def test_error_result_requires_explicit_outcome_classification(self):
        raw_error = '{"error":"transport outcome unclear"}'
        binding, _ = self._binding(
            handler=lambda arguments: raw_error, classifier=lambda result: Outcome.UNKNOWN,
        )
        action, permit = self._approved(binding=binding)
        result = binding.dispatch(action, permit)
        self._assert_unknown(result)
        self.assertEqual(self._status(action), EffectStatus.UNKNOWN)
        self.assertNotIn("transport outcome unclear", result)

    def test_raw_arguments_and_results_are_not_stored_in_effect_ledger(self):
        input_secret = "private-tool-argument-6421"
        output_secret = "private-tool-result-7312"
        raw = {"_multimodal": True, "content": [{"type": "text", "text": output_secret}]}
        binding, _ = self._binding(handler=lambda arguments: raw)
        action, permit = self._approved(binding=binding, arguments={"value": input_secret})
        self.assertIs(binding.dispatch(action, permit), raw)
        payloads = canonical_json([event.payload for event in self.store.verify_stream(
            action.stream_id,
        )])
        self.assertNotIn(input_secret, payloads)
        self.assertNotIn(output_secret, payloads)
        self.assertIsNotNone(self.gateway.effects.get(action.stream_id, action.effect_id).result_digest)

    def test_namespace_toolset_and_async_admission_constraints(self):
        for entry in (
            self._entry(name="terminal"), self._entry(toolset="terminal"),
            self._entry(is_async=True),
        ):
            with self.subTest(name=entry.name, toolset=entry.toolset, is_async=entry.is_async):
                with self.assertRaises(ValueError):
                    self._binding(entry=entry)

    def test_misdeclared_async_or_lazy_handlers_are_not_admitted(self):
        async def coroutine(arguments):
            return self.result

        async def async_generator(arguments):
            yield self.result

        def generator(arguments):
            yield self.result

        class AsyncCallable:
            async def __call__(self, arguments):
                return "not eager"

        class GeneratorCallable:
            def __call__(self, arguments):
                yield "not eager"

        for handler in (coroutine, async_generator, generator, AsyncCallable(), GeneratorCallable()):
            with self.subTest(handler=type(handler).__name__):
                entry = self._entry(handler=handler, is_async=False)
                with self.assertRaises(ValueError):
                    self._binding(entry=entry)
                self.assertIs(entry.handler, handler)
        with self.assertRaises(ValueError):
            self._binding(entry=self._entry(handler=42))

    def test_dynamic_schema_is_excluded_at_admission_and_live_dispatch(self):
        def dynamic():
            return {"parameters": {"type": "object"}}

        entry = self._entry(dynamic_schema_overrides=dynamic)
        original = entry.handler
        with self.assertRaises(ValueError):
            self._binding(entry=entry)
        self.assertIs(entry.handler, original)
        action, permit = self._approved()
        self.registry.before_handler = lambda: setattr(
            self.registry.entry, "dynamic_schema_overrides", dynamic,
        )
        self._assert_denied(self.binding.dispatch(action, permit))
        self.assertEqual(self.calls, [])
        self.assertEqual(self._status(action), EffectStatus.PERMITTED)

    def test_missing_capability_pin_prevents_installing_wrapper(self):
        entry = self._entry()
        registry = _FaultRegistry(entry, self.scope.profile_id)
        original = entry.handler
        with self.assertRaises(CapabilityAdmissionError):
            HermesRegistryGateway(
                registry=registry, gateway=self.gateway, capabilities=CapabilityRegistry(),
                tool_name=entry.name, plugin_id=self.manifest.plugin_id,
                validate_arguments=self._validate, classify_result=lambda result: Outcome.SUCCEEDED,
            )
        self.assertIs(entry.handler, original)

    def test_duplicate_binding_cannot_wrap_an_already_admitted_handler(self):
        with self.assertRaises(ValueError):
            HermesRegistryGateway(
                registry=self.registry, gateway=self.gateway, capabilities=self.capabilities,
                tool_name="aetheros_echo", plugin_id=self.manifest.plugin_id,
                validate_arguments=self._validate, classify_result=lambda result: Outcome.SUCCEEDED,
            )


if __name__ == "__main__":
    unittest.main()
