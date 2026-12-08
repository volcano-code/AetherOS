"""Durable admission races across real SQLite connections.

Interleaving hooks schedule another host's committed revocation immediately
before the first host's transaction. Handlers are controlled Python callables;
these tests are not evidence of a running Hermes worker or external provider.
"""

from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.capabilities import (
    CapabilityAdmissionError, CapabilityManifest, DurableCapabilityRegistry,
)
from aetheros.delivery.artifacts import DeliveryArtifactStore
from aetheros.effects import EffectCoordinator, EffectStatus, EffectTransitionError
from aetheros.effects.gateway import (
    DispatchDenied, DispatchGateway, DispatchOutcomeUnknown, DispatchScope, Outcome,
    PreparedDispatch, ToolIdentity,
)
from aetheros.ledger import ConcurrentAppendError, SQLiteEventStore
from aetheros.security.approval import ApprovalRequest, decide


def approved(request_id, owner, digest):
    return decide(
        ApprovalRequest(request_id, owner, digest),
        actor_id=owner, action_digest=digest, approve=True,
    )


@contextmanager
def interleave_before(store, event_type, callback):
    """Commit a second connection's action after the first read its guards."""
    original = store.append_batch
    observed_heads = []

    def append(events, *, expected_heads, **kwargs):
        events = tuple(events)
        if not observed_heads and any(event.event_type == event_type for event in events):
            observed_heads.append(dict(expected_heads))
            callback()
        return original(events, expected_heads=expected_heads, **kwargs)

    with patch.object(store, "append_batch", side_effect=append):
        yield observed_heads


class DurableDispatchFixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        database = self.root / "ledger.sqlite"
        self.store = SQLiteEventStore(database)
        self.other_store = SQLiteEventStore(database)
        self.addCleanup(self.store.close)
        self.addCleanup(self.other_store.close)
        self.artifacts = DeliveryArtifactStore(self.root / "capability-manifests")
        self.owner = "owner:one"
        self.capabilities = DurableCapabilityRegistry(
            self.store, self.artifacts, owner_id=self.owner,
        )
        self.other_capabilities = DurableCapabilityRegistry(
            self.other_store, self.artifacts, owner_id=self.owner,
        )
        self.manifest = CapabilityManifest("test.echo", "1")
        self.review(self.manifest)
        self.scope = DispatchScope(
            principal_id="agent:one", approver_id=self.owner, task_id="task:one",
            execution_id="execution:one", hermes_session_id="session:one",
            profile_id="profile:one", harness_digest="a" * 64, origin="host:registry",
        )
        self.capabilities.pin(self.scope.hermes_session_id, self.manifest)
        self.now = datetime.now(timezone.utc)
        self.calls = []
        self.tool = ToolIdentity("aetheros_echo", "b" * 64, self.manifest.digest)
        self.snapshot = self.current_snapshot()
        self.gateway = self.bound_gateway(self.snapshot)

    def review(self, manifest, *, registry=None):
        return (registry or self.capabilities).review(manifest, approval=approved(
            str(uuid4()), self.owner, "sha256:" + manifest.digest,
        ))

    def revoke(self):
        return self.other_capabilities.revoke(self.manifest, request_id=str(uuid4()))

    def current_snapshot(self):
        return self.capabilities.admission_snapshot(
            self.scope.hermes_session_id, self.manifest.plugin_id, owner_id=self.owner,
        )

    def migrate(self, manifest):
        registry = self.other_capabilities
        digest = registry.migration_digest(self.scope.hermes_session_id, manifest)
        return registry.migrate_pin(self.scope.hermes_session_id, manifest, approval=approved(
            str(uuid4()), self.owner, digest,
        ))

    def bound_gateway(self, snapshot):
        def guard():
            current = self.current_snapshot()
            if current.binding_digest != snapshot.binding_digest:
                raise DispatchDenied("the reviewed admission generation has changed")
            return current.expected_heads

        return DispatchGateway(
            self.store, self.scope, clock=lambda: self.now,
            admission_digest=snapshot.binding_digest, admission_guard=guard,
        )

    def prepare(self, *, effect_id=None):
        return self.gateway.prepare(
            self.tool, {"value": "reviewed"}, expires_at=self.now + timedelta(minutes=5),
            effect_id=effect_id,
        )

    def permit(self, action):
        return self.gateway.issue_permit(action, approved(
            "dispatch-review", self.owner, action.action_digest,
        ))

    def invoke(self, arguments):
        self.calls.append(arguments)
        return {"result": "confirmed"}

    def dispatch(self, action, permit, invoke=None):
        return self.gateway.dispatch(
            action, permit, invoke or self.invoke, classify_result=lambda _: Outcome.SUCCEEDED,
        )

    def effect(self, action):
        return EffectCoordinator(self.store).get(action.stream_id, action.effect_id)

    def assert_replay_blocked(self, action, permit):
        count = len(self.calls)
        with self.assertRaises((CapabilityAdmissionError, DispatchDenied, EffectTransitionError)):
            self.dispatch(action, permit)
        self.assertEqual(len(self.calls), count)
        events = self.store.verify_stream(action.stream_id)
        self.assertEqual(sum(e.event_type == "effect.dispatch_started" for e in events), 1)


class DurableCapabilityDispatchTests(DurableDispatchFixture):
    def test_revoke_wins_before_intent_transaction_without_creating_effect(self):
        effect_id = str(uuid4())
        action = PreparedDispatch(
            effect_id, self.scope, self.tool, {"value": "reviewed"},
            self.now + timedelta(minutes=5), self.snapshot.binding_digest,
        )
        with interleave_before(self.store, "effect.intent_recorded", self.revoke) as heads:
            with self.assertRaises(ConcurrentAppendError):
                self.prepare(effect_id=effect_id)
        self.assertEqual(len(heads), 1)
        self.assertTrue(self.snapshot.expected_heads.items() <= heads[0].items())
        self.assertEqual(self.store.verify_stream(action.stream_id), ())
        self.assertEqual(self.calls, [])

    def test_revoke_wins_before_permit_transaction_without_issuing_permit(self):
        action = self.prepare()
        with interleave_before(self.store, "effect.permit_issued", self.revoke) as heads:
            with self.assertRaises(ConcurrentAppendError):
                self.permit(action)
        self.assertEqual(len(heads), 1)
        self.assertEqual(self.effect(action).status, EffectStatus.INTENT_RECORDED)
        self.assertEqual(len(self.store.verify_stream(action.stream_id)), 1)
        self.assertEqual(self.calls, [])

    def test_revoke_wins_before_consume_transaction_without_calling_handler(self):
        action = self.prepare()
        permit = self.permit(action)
        with interleave_before(self.store, "effect.dispatch_started", self.revoke) as heads:
            with self.assertRaises(ConcurrentAppendError):
                self.dispatch(action, permit)
        self.assertEqual(len(heads), 1)
        self.assertEqual(self.effect(action).status, EffectStatus.PERMITTED)
        self.assertEqual(self.calls, [])
        self.assertNotIn("effect.dispatch_started", [
            event.event_type for event in self.store.verify_stream(action.stream_id)
        ])

    def test_consumed_then_revoked_is_unknown_and_cannot_replay(self):
        action = self.prepare()
        permit = self.permit(action)
        begin = self.gateway.effects.begin_dispatch

        def consume_then_revoke(**kwargs):
            result = begin(**kwargs)
            self.revoke()
            return result

        with patch.object(self.gateway.effects, "begin_dispatch", side_effect=consume_then_revoke):
            with self.assertRaises(DispatchOutcomeUnknown):
                self.dispatch(action, permit)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.effect(action).status, EffectStatus.UNKNOWN)
        self.assert_replay_blocked(action, permit)

    def test_revocation_during_successful_handler_does_not_erase_known_outcome(self):
        action = self.prepare()
        permit = self.permit(action)

        def invoke(arguments):
            self.assertEqual(self.effect(action).status, EffectStatus.DISPATCH_STARTED)
            self.revoke()
            return self.invoke(arguments)

        self.assertEqual(self.dispatch(action, permit, invoke), {"result": "confirmed"})
        self.assertEqual(self.effect(action).status, EffectStatus.SUCCEEDED)
        self.assertEqual(len(self.calls), 1)
        self.assert_replay_blocked(action, permit)

    def test_revocation_during_unconfirmed_handler_still_allows_unknown_record(self):
        action = self.prepare()
        permit = self.permit(action)

        def invoke(arguments):
            self.invoke(arguments)
            self.revoke()
            raise TimeoutError("controlled result loss after dispatch")

        with self.assertRaises(DispatchOutcomeUnknown):
            self.dispatch(action, permit, invoke)
        self.assertEqual(self.effect(action).status, EffectStatus.UNKNOWN)
        self.assertEqual(len(self.calls), 1)
        self.assert_replay_blocked(action, permit)

    def test_unbound_gateway_cannot_issue_or_consume_a_bound_action(self):
        action = self.prepare()
        unbound = DispatchGateway(self.store, self.scope, clock=lambda: self.now)
        with self.assertRaises(DispatchDenied):
            unbound.issue_permit(action, approved("review", self.owner, action.action_digest))
        permit = self.permit(action)
        with self.assertRaises(DispatchDenied):
            unbound.dispatch(action, permit, self.invoke, classify_result=lambda _: Outcome.SUCCEEDED)
        self.assertEqual(self.effect(action).status, EffectStatus.PERMITTED)
        self.assertEqual(self.calls, [])

    def test_same_digest_regrant_and_explicit_migration_do_not_revive_old_action(self):
        action = self.prepare()
        permit = self.permit(action)
        self.revoke()
        self.review(self.manifest, registry=self.other_capabilities)
        with self.assertRaises(CapabilityAdmissionError):
            self.current_snapshot()
        with self.assertRaises(CapabilityAdmissionError):
            self.dispatch(action, permit)
        self.migrate(self.manifest)
        current = self.current_snapshot()
        self.assertEqual(current.pin, self.snapshot.pin)
        self.assertNotEqual(current.binding_digest, self.snapshot.binding_digest)
        with self.assertRaises(DispatchDenied):
            self.dispatch(action, permit)
        self.assertEqual(self.effect(action).status, EffectStatus.PERMITTED)
        self.assertEqual(self.calls, [])
        self.gateway = self.bound_gateway(current)
        fresh = self.prepare()
        self.dispatch(fresh, self.permit(fresh))
        self.assertEqual(self.effect(fresh).status, EffectStatus.SUCCEEDED)
        self.assertEqual(len(self.calls), 1)

    def test_a_to_b_to_a_pin_migration_does_not_revive_old_action(self):
        action = self.prepare()
        permit = self.permit(action)
        second = replace(self.manifest, version="2", commands=("new-command",))
        self.review(second, registry=self.other_capabilities)
        self.migrate(second)
        self.migrate(self.manifest)
        current = self.current_snapshot()
        self.assertEqual(current.pin, self.snapshot.pin)
        self.assertNotEqual(current.binding_digest, self.snapshot.binding_digest)
        with self.assertRaises(DispatchDenied):
            self.dispatch(action, permit)
        self.assertEqual(self.effect(action).status, EffectStatus.PERMITTED)
        self.assertEqual(self.calls, [])

    def test_snapshot_rejects_other_owner_even_with_identical_session_and_plugin(self):
        with self.assertRaises(CapabilityAdmissionError):
            self.capabilities.admission_snapshot(
                self.scope.hermes_session_id, self.manifest.plugin_id, owner_id="other-owner",
            )


class LegacyDispatchDigestCompatibilityTests(unittest.TestCase):
    def test_unbound_action_keeps_the_phase15_v1_digest(self):
        scope = DispatchScope(
            principal_id="agent:one", approver_id="owner:one", task_id="task:one",
            execution_id="execution:one", hermes_session_id="session:one",
            profile_id="profile:one", harness_digest="a" * 64, origin="host:registry",
        )
        action = PreparedDispatch(
            "11111111-1111-4111-8111-111111111111", scope,
            ToolIdentity("aetheros_echo", "b" * 64, "c" * 64), {"value": "legacy"},
            datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc),
        )
        # Golden value obtained from the Phase 1.5 implementation (1f03939).
        self.assertEqual(action.action_digest,
                         "sha256:72e1f6721cd5cc1fbad34c682016cc73773c8e979f6189ec3ebd60c34f640d2b")
        self.assertIsNone(action.admission_digest)
        bound = replace(action, admission_digest="d" * 64)
        self.assertNotEqual(bound.action_digest, action.action_digest)


if __name__ == "__main__":
    unittest.main()
