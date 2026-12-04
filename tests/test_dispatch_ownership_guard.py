"""Effect mutations must CAS the same durable ownership snapshot as the host.

These tests use two real SQLite connections and the actual lease state machine.
The controlled handler has no filesystem side effect; filesystem fencing itself
is tested separately. Fixture evidence digests model a host-confirmed closed gate.
"""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.effects import EffectStatus, EffectTransitionError
from aetheros.effects.gateway import (
    DispatchDenied,
    DispatchGateway,
    DispatchOutcomeUnknown,
    DispatchScope,
    Outcome,
    ToolIdentity,
)
from aetheros.ledger import ConcurrentAppendError, SQLiteEventStore
from aetheros.security.approval import ApprovalRequest, decide
from aetheros.tasks.workspace_lease import (
    LeaseScope,
    WorkspaceLeaseCoordinator,
    WorkspaceLeaseError,
)


class DispatchOwnershipGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.database = Path(self.tmp.name) / "ledger.sqlite"
        self.store = SQLiteEventStore(self.database)
        self.other_store = SQLiteEventStore(self.database)
        self.now = datetime(2026, 12, 4, tzinfo=timezone.utc)
        self.scope = DispatchScope(
            principal_id="host", approver_id="owner", task_id="task",
            execution_id=str(uuid4()), hermes_session_id="worker",
            profile_id="workspace", harness_digest="a" * 64, origin="test.registry",
        )
        self.tool = ToolIdentity("reviewed-tool", "b" * 64, "c" * 64)
        self.leases = WorkspaceLeaseCoordinator(self.store, clock=lambda: self.now)
        self.other_leases = WorkspaceLeaseCoordinator(self.other_store, clock=lambda: self.now)
        self.gateway = DispatchGateway(
            self.store, self.scope, clock=lambda: self.now, guard=self.guard,
        )
        self.action = self.gateway.prepare(
            self.tool, {"reviewed": "exact arguments"},
            expires_at=self.now + timedelta(minutes=5),
        )
        lease_scope = LeaseScope(
            self.scope.task_id, self.scope.execution_id, self.action.effect_id,
            self.action.action_digest, "d" * 64,
        )
        self.lease = self.leases.commit(self.leases.plan_acquire(
            lease_scope, owner_id=str(uuid4()), ttl_seconds=30,
        ))
        self.receipt = decide(
            ApprovalRequest("review", "owner", self.action.action_digest),
            actor_id="owner", action_digest=self.action.action_digest, approve=True,
        )
        self.calls = []

    def tearDown(self):
        self.other_store.close()
        self.store.close()
        self.tmp.cleanup()

    def guard(self):
        current, head = self.leases.require_active(self.lease)
        return {current.stream_id: head}

    def transfer_owner(self):
        # The fixture's controlled handler never writes external files. A real
        # task host must obtain this evidence from the actual filesystem fence.
        release = self.other_leases.plan_release(
            self.lease, fence_evidence_digest="e" * 64,
        )
        self.other_leases.commit(release)
        new_scope = replace(
            self.lease.scope, task_id="new-task", execution_id=str(uuid4()),
            effect_id=str(uuid4()), action_digest="sha256:" + "f" * 64,
        )
        self.new_lease = self.other_leases.commit(self.other_leases.plan_acquire(
            new_scope, owner_id=str(uuid4()), ttl_seconds=30,
        ))
        self.assertEqual(self.new_lease.epoch, self.lease.epoch + 1)

    def interleave_at(self, event_type):
        original = self.store.append_batch
        fired = False

        def append_batch(events, *, expected_heads):
            nonlocal fired
            if not fired and any(event.event_type == event_type for event in events):
                fired = True
                self.assertIn(self.lease.stream_id, expected_heads)
                self.transfer_owner()
            return original(events, expected_heads=expected_heads)

        return patch.object(self.store, "append_batch", side_effect=append_batch)

    def effect(self):
        return self.gateway.effects.get(self.action.stream_id, self.action.effect_id)

    def event_types(self):
        return [event.event_type for event in self.store.verify_stream(self.action.stream_id)]

    def invoke(self, arguments):
        self.calls.append(arguments)
        return {"confirmed": True}

    def test_stale_ownership_snapshot_cannot_issue_a_permit(self):
        with self.interleave_at("effect.permit_issued"):
            with self.assertRaises(ConcurrentAppendError):
                self.gateway.issue_permit(self.action, self.receipt)
        self.assertEqual(self.effect().status, EffectStatus.INTENT_RECORDED)
        self.assertEqual(self.event_types(), ["effect.intent_recorded"])
        self.assertEqual(self.calls, [])

    def test_stale_ownership_snapshot_cannot_consume_permit_or_invoke(self):
        permit = self.gateway.issue_permit(self.action, self.receipt)
        with self.interleave_at("effect.dispatch_started"):
            with self.assertRaises(ConcurrentAppendError):
                self.gateway.dispatch(
                    self.action, permit, self.invoke, classify_result=lambda _: Outcome.SUCCEEDED,
                )
        self.assertEqual(self.effect().status, EffectStatus.PERMITTED)
        self.assertNotIn("effect.dispatch_started", self.event_types())
        self.assertEqual(self.calls, [])

    def test_guard_is_rechecked_after_consumption_before_handler(self):
        permit = self.gateway.issue_permit(self.action, self.receipt)
        original = self.gateway.effects.begin_dispatch

        def consume_then_transfer(**kwargs):
            result = original(**kwargs)
            self.transfer_owner()
            return result

        with patch.object(self.gateway.effects, "begin_dispatch", side_effect=consume_then_transfer):
            with self.assertRaises(DispatchOutcomeUnknown):
                self.gateway.dispatch(
                    self.action, permit, self.invoke, classify_result=lambda _: Outcome.SUCCEEDED,
                )
        self.assertEqual(self.calls, [])
        self.assertEqual(self.effect().status, EffectStatus.DISPATCH_STARTED)
        self.assertNotIn("effect.settled", self.event_types())
        self.assertNotIn("effect.unknown", self.event_types())

    def test_late_success_cannot_settle_after_owner_changes(self):
        permit = self.gateway.issue_permit(self.action, self.receipt)
        with self.interleave_at("effect.settled"):
            with self.assertRaises(DispatchOutcomeUnknown):
                self.gateway.dispatch(
                    self.action, permit, self.invoke, classify_result=lambda _: Outcome.SUCCEEDED,
                )
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.effect().status, EffectStatus.DISPATCH_STARTED)
        self.assertNotIn("effect.settled", self.event_types())
        self.assertNotIn("effect.unknown", self.event_types())
        with self.assertRaises(WorkspaceLeaseError):
            self.gateway.dispatch(
                self.action, permit, self.invoke, classify_result=lambda _: Outcome.SUCCEEDED,
            )
        self.assertEqual(len(self.calls), 1)

    def test_stale_owner_cannot_mark_unknown_under_the_new_owners_head(self):
        permit = self.gateway.issue_permit(self.action, self.receipt)

        def uncertain(arguments):
            self.calls.append(arguments)
            raise RuntimeError("unconfirmed handler")

        with self.interleave_at("effect.unknown"):
            with self.assertRaises(DispatchOutcomeUnknown):
                self.gateway.dispatch(
                    self.action, permit, uncertain, classify_result=lambda _: Outcome.SUCCEEDED,
                )
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.effect().status, EffectStatus.DISPATCH_STARTED)
        self.assertEqual(self.event_types(), [
            "effect.intent_recorded", "effect.permit_issued", "effect.dispatch_started",
        ])

    def test_current_owner_can_record_unknown_without_fabricating_failure(self):
        permit = self.gateway.issue_permit(self.action, self.receipt)
        with self.assertRaises(DispatchOutcomeUnknown):
            self.gateway.dispatch(
                self.action, permit, self.invoke, classify_result=lambda _: Outcome.UNKNOWN,
            )
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.effect().status, EffectStatus.UNKNOWN)
        self.assertNotIn("effect.settled", self.event_types())

    def test_empty_or_nonmapping_guard_is_rejected_before_authority_changes(self):
        for value in ({}, None, [], "not a snapshot"):
            with self.subTest(value=value):
                gateway = DispatchGateway(
                    self.store, self.scope, clock=lambda: self.now, guard=lambda: value,
                )
                with self.assertRaises(DispatchDenied):
                    gateway.issue_permit(self.action, self.receipt)
                self.assertEqual(self.effect().status, EffectStatus.INTENT_RECORDED)
        self.assertEqual(self.event_types(), ["effect.intent_recorded"])

    def test_malformed_guard_head_before_handler_is_not_treated_as_ownership(self):
        checks = 0

        def guard():
            nonlocal checks
            checks += 1
            # Issue and durable consumption see valid ownership. The next host
            # check must validate its snapshot shape even without an append.
            if checks == 3:
                return {self.lease.stream_id: "not-a-verified-head"}
            return self.guard()

        gateway = DispatchGateway(self.store, self.scope, clock=lambda: self.now, guard=guard)
        permit = gateway.issue_permit(self.action, self.receipt)
        with self.assertRaises(DispatchOutcomeUnknown):
            gateway.dispatch(
                self.action, permit, self.invoke, classify_result=lambda _: Outcome.SUCCEEDED,
            )
        self.assertEqual(self.calls, [])
        self.assertEqual(self.effect().status, EffectStatus.UNKNOWN)

    def test_guard_cannot_override_the_effect_streams_own_snapshot(self):
        gateway = DispatchGateway(
            self.store, self.scope, clock=lambda: self.now,
            guard=lambda: {self.action.stream_id: "0" * 64, **self.guard()},
        )
        with self.assertRaises(EffectTransitionError):
            gateway.issue_permit(self.action, self.receipt)
        self.assertEqual(self.effect().status, EffectStatus.INTENT_RECORDED)

    def test_healthy_guarded_execution_and_original_unguarded_api_both_work(self):
        for guarded in (True, False):
            with self.subTest(guarded=guarded):
                gateway = DispatchGateway(
                    self.store, self.scope, clock=lambda: self.now,
                    guard=self.guard if guarded else None,
                )
                action = self.action if guarded else gateway.prepare(
                    self.tool, {"controlled": "fixture"},
                    expires_at=self.now + timedelta(minutes=5),
                )
                receipt = decide(
                    ApprovalRequest("fixture-review", "owner", action.action_digest),
                    actor_id="owner", action_digest=action.action_digest, approve=True,
                )
                permit = gateway.issue_permit(action, receipt)
                result = gateway.dispatch(
                    action, permit, self.invoke, classify_result=lambda _: Outcome.SUCCEEDED,
                )
                self.assertEqual(result, {"confirmed": True})
                self.assertEqual(gateway.effects.get(action.stream_id, action.effect_id).status,
                                 EffectStatus.SUCCEEDED)


if __name__ == "__main__":
    unittest.main()
