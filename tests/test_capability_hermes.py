"""Durable host admission around the existing controlled Hermes registry fixture.

This exercises the production wrapper with real SQLite authority. The fixture
is deliberately not an actual Hermes checkout or subprocess; those remain
covered by the separate pinned-runtime CI probe.
"""

from dataclasses import replace
from datetime import timedelta
import json
import unittest

from aetheros.capabilities import CapabilityAdmissionError
from aetheros.effects import EffectStatus
from aetheros.effects.gateway import DispatchDenied, DispatchGateway, Outcome
from aetheros.integrations.hermes.registry_gateway import HermesRegistryGateway
from test_capability_dispatch import DurableDispatchFixture, approved, interleave_before
from test_hermes_registry_gateway import _Entry, _FaultRegistry


class DurableCapabilityHermesTests(DurableDispatchFixture):
    def setUp(self):
        super().setUp()
        self.raw_gateway = DispatchGateway(self.store, self.scope, clock=lambda: self.now)
        self.binding, self.registry = self.bind(self.raw_gateway)

    def bind(self, gateway):
        def handler(arguments):
            self.calls.append(arguments)
            return '{"result":"confirmed"}'

        def validate(arguments):
            if set(arguments) != {"value"} or type(arguments["value"]) is not str:
                raise ValueError("one string value is required")

        entry = _Entry(
            name="aetheros_echo", toolset="aetheros",
            schema={"name": "aetheros_echo", "parameters": {
                "type": "object", "properties": {"value": {"type": "string"}},
                "required": ["value"], "additionalProperties": False,
            }}, handler=handler,
        )
        registry = _FaultRegistry(entry, gateway.scope.profile_id)
        binding = HermesRegistryGateway(
            registry=registry, gateway=gateway, capabilities=self.capabilities,
            tool_name=entry.name, plugin_id=self.manifest.plugin_id,
            validate_arguments=validate, classify_result=lambda _: Outcome.SUCCEEDED,
        )
        return binding, registry

    def prepare(self):
        return self.binding.prepare(
            {"value": "reviewed"}, expires_at=self.now + timedelta(minutes=5),
        )

    def permit(self, action):
        return self.binding.issue_permit(action, approved(
            "hermes-dispatch-review", self.owner, action.action_digest,
        ))

    def assert_denied(self, result):
        payload = json.loads(result)
        self.assertEqual(payload["aetheros_code"], "dispatch_denied")
        self.assertFalse(payload["outcome_uncertain"])

    def test_binding_issues_bound_permit_and_preserves_unbound_input_gateway(self):
        action = self.prepare()
        self.assertIsNot(self.binding.gateway, self.raw_gateway)
        self.assertEqual(action.admission_digest, self.snapshot.binding_digest)
        with self.assertRaises(DispatchDenied):
            self.raw_gateway.issue_permit(action, approved("review", self.owner, action.action_digest))
        permit = self.permit(action)
        self.assertEqual(self.binding.dispatch(action, permit), '{"result":"confirmed"}')
        self.assertEqual(self.effect(action).status, EffectStatus.SUCCEEDED)
        self.assert_denied(self.binding.dispatch(action, permit))
        self.assertEqual(self.calls, [{"value": "reviewed"}])

    def test_registry_revocation_after_preflight_denies_before_consume_and_handler(self):
        action = self.prepare()
        permit = self.permit(action)
        self.registry.before_handler = self.revoke
        self.assert_denied(self.binding.dispatch(action, permit))
        self.assertEqual(self.effect(action).status, EffectStatus.PERMITTED)
        self.assertEqual(self.calls, [])

    def test_revoke_before_consume_transaction_denies_with_actual_sqlite_cas(self):
        action = self.prepare()
        permit = self.permit(action)
        with interleave_before(self.store, "effect.dispatch_started", self.revoke) as heads:
            self.assert_denied(self.binding.dispatch(action, permit))
        self.assertEqual(len(heads), 1)
        self.assertEqual(self.effect(action).status, EffectStatus.PERMITTED)
        self.assertEqual(self.calls, [])

    def test_owner_mismatch_cannot_bind_an_identical_tool_and_session(self):
        wrong_scope = replace(self.scope, approver_id="different-owner")
        with self.assertRaises(CapabilityAdmissionError):
            self.bind(DispatchGateway(self.store, wrong_scope, clock=lambda: self.now))

    def test_store_mismatch_cannot_bind_even_for_same_sqlite_database(self):
        with self.assertRaises(ValueError):
            self.bind(DispatchGateway(self.other_store, self.scope, clock=lambda: self.now))

    def test_same_digest_regrant_repin_invalidates_cached_wrapper_generation(self):
        action = self.prepare()
        permit = self.permit(action)
        self.revoke()
        self.review(self.manifest, registry=self.other_capabilities)
        self.migrate(self.manifest)
        self.assertEqual(self.current_snapshot().pin, self.snapshot.pin)
        self.assert_denied(self.binding.dispatch(action, permit))
        with self.assertRaises(DispatchDenied):
            self.prepare()
        self.assertEqual(self.effect(action).status, EffectStatus.PERMITTED)
        self.assertEqual(self.calls, [])

    def test_a_to_b_to_a_pin_is_not_the_same_wrapper_authority(self):
        action = self.prepare()
        permit = self.permit(action)
        second = replace(self.manifest, version="2")
        self.review(second, registry=self.other_capabilities)
        self.migrate(second)
        self.migrate(self.manifest)
        self.assertEqual(self.current_snapshot().pin, self.snapshot.pin)
        self.assert_denied(self.binding.dispatch(action, permit))
        with self.assertRaises(DispatchDenied):
            self.permit(action)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
