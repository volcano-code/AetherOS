"""Durable ownership, heartbeat, fencing evidence and no-replay lease contracts."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
from threading import Barrier
import unittest
from uuid import uuid4

from aetheros.ledger import ConcurrentAppendError, EventAppend, GENESIS_HASH, SQLiteEventStore
from aetheros.ledger.models import canonical_json
from aetheros.tasks.workspace_lease import (
    LeaseScope,
    LeaseStatus,
    WorkspaceLeaseCoordinator,
    WorkspaceLeaseError,
)


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)


class WorkspaceLeaseTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.database = Path(temporary.name) / "ledger.sqlite"
        self.store = SQLiteEventStore(self.database)
        self.addCleanup(self.store.close)
        self.clock = Clock()
        self.leases = WorkspaceLeaseCoordinator(self.store, clock=self.clock)
        self.scope = LeaseScope("task-1", "execution-1", "effect-1", "sha256:" + "a" * 64, "b" * 64)
        self.owner = str(uuid4())
        self.fence_digest = "c" * 64

    def acquire(self, scope=None, *, ttl_seconds=30):
        plan = self.leases.plan_acquire(scope or self.scope, owner_id=self.owner, ttl_seconds=ttl_seconds)
        return self.leases.commit(plan)

    def release(self, lease):
        return self.leases.commit(self.leases.plan_release(lease, fence_evidence_digest=self.fence_digest))

    def test_acquisition_can_commit_atomically_with_task_claim_and_survives_restart(self):
        plan = self.leases.plan_acquire(self.scope, owner_id=self.owner)
        self.assertIsNone(self.leases.read(self.scope.workspace_digest))
        self.store.append_batch(
            (
                EventAppend("task:task-1", "task.state_changed", "host", {"to_state": "running"}),
                plan.event,
            ),
            expected_heads={"task:task-1": GENESIS_HASH, **plan.expected_heads},
        )
        with SQLiteEventStore(self.database) as reopened:
            fresh = WorkspaceLeaseCoordinator(reopened, clock=self.clock)
            lease, head = fresh.snapshot(self.scope.workspace_digest)
            self.assertEqual(lease, plan.lease)
            self.assertEqual(head, reopened.verify_stream(lease.stream_id)[-1].event_hash)
            self.assertEqual(fresh.require_active(lease), (lease, head))
        self.assertEqual(lease.epoch, 1)
        self.assertEqual(lease.status, LeaseStatus.ACTIVE)
        self.assertEqual(lease.expires_at - lease.acquired_at, timedelta(seconds=30))

    def test_failed_claim_batch_cannot_leave_a_lease_behind(self):
        plan = self.leases.plan_acquire(self.scope, owner_id=self.owner)
        with self.assertRaises(ValueError):
            self.store.append_batch(
                (plan.event, EventAppend("task:task-1", "task.state_changed", "", {})),
                expected_heads={**plan.expected_heads, "task:task-1": GENESIS_HASH},
            )
        self.assertIsNone(self.leases.read(self.scope.workspace_digest))
        self.assertEqual(self.store.verify_stream("task:task-1"), ())

    def test_competing_owners_on_two_connections_acquire_only_one_epoch(self):
        with SQLiteEventStore(self.database) as second_store:
            second = WorkspaceLeaseCoordinator(second_store, clock=self.clock)
            first_plan = self.leases.plan_acquire(self.scope, owner_id=self.owner)
            second_plan = second.plan_acquire(self.scope, owner_id=str(uuid4()))
            barrier = Barrier(2)

            def commit(pair):
                coordinator, plan = pair
                barrier.wait(timeout=5)
                try:
                    return coordinator.commit(plan)
                except ConcurrentAppendError:
                    return None

            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(commit, ((self.leases, first_plan), (second, second_plan))))
            winners = [result for result in results if result is not None]
            self.assertEqual(len(winners), 1)
            self.assertEqual(self.leases.read(self.scope.workspace_digest), winners[0])
            self.assertEqual(len(self.store.verify_stream(winners[0].stream_id)), 1)

    def test_heartbeat_extends_current_owner_without_changing_epoch_or_scope(self):
        original = self.acquire()
        self.clock.advance(10)
        renewed = self.leases.renew(original)
        self.assertEqual(renewed.epoch, original.epoch)
        self.assertEqual(renewed.scope, original.scope)
        self.assertEqual(renewed.owner_id, original.owner_id)
        self.assertEqual(renewed.acquired_at, original.acquired_at)
        self.assertEqual(renewed.heartbeat_at, self.clock.now)
        self.assertEqual(renewed.expires_at, original.expires_at + timedelta(seconds=10))
        self.clock.advance(5)
        # A handle names an owner epoch; a new heartbeat reads the latest head.
        latest = self.leases.renew(original)
        self.assertEqual(self.leases.require_active(original)[0], latest)
        self.assertEqual(len(self.store.verify_stream(original.stream_id)), 3)

    def test_stale_heartbeat_plan_cannot_overwrite_a_newer_renewal(self):
        lease = self.acquire()
        self.clock.advance(5)
        stale = self.leases.plan_renew(lease)
        self.clock.advance(1)
        latest = self.leases.renew(lease)
        with self.assertRaises(ConcurrentAppendError):
            self.leases.commit(stale)
        self.assertEqual(self.leases.read(self.scope.workspace_digest), latest)

    def test_wrong_owner_epoch_or_execution_scope_cannot_renew_or_release(self):
        lease = self.acquire()
        self.clock.advance(1)
        variants = (
            replace(lease, owner_id=str(uuid4())),
            replace(lease, epoch=lease.epoch + 1),
            replace(lease, scope=replace(lease.scope, task_id="other-task")),
            replace(lease, scope=replace(lease.scope, execution_id="other-execution")),
            replace(lease, scope=replace(lease.scope, effect_id="other-effect")),
            replace(lease, scope=replace(lease.scope, action_digest="sha256:" + "d" * 64)),
        )
        for candidate in variants:
            with self.subTest(candidate=candidate):
                with self.assertRaises(WorkspaceLeaseError):
                    self.leases.require_active(candidate)
                with self.assertRaises(WorkspaceLeaseError):
                    self.leases.plan_renew(candidate)
                with self.assertRaises(WorkspaceLeaseError):
                    self.leases.plan_release(candidate, fence_evidence_digest=self.fence_digest)
        self.assertEqual(len(self.store.verify_stream(lease.stream_id)), 1)

    def test_expiry_never_renews_or_transfers_ownership_automatically(self):
        lease = self.acquire(ttl_seconds=1)
        self.clock.advance(1)
        with self.assertRaises(WorkspaceLeaseError):
            self.leases.require_active(lease)
        with self.assertRaises(WorkspaceLeaseError):
            self.leases.plan_renew(lease)
        with self.assertRaises(WorkspaceLeaseError):
            self.leases.plan_acquire(replace(self.scope, effect_id="other"), owner_id=str(uuid4()))
        self.assertEqual(self.leases.read(self.scope.workspace_digest), lease)

    def test_fenced_recovery_requires_expiry_or_previously_unknown_owner(self):
        lease = self.acquire()
        with self.assertRaises(WorkspaceLeaseError):
            self.leases.plan_revoke(lease, actor_id="recovery", fence_evidence_digest=self.fence_digest)
        self.clock.advance(30)
        revoked = self.leases.commit(self.leases.plan_revoke(
            lease, actor_id="recovery", fence_evidence_digest=self.fence_digest,
        ))
        self.assertEqual(revoked.status, LeaseStatus.REVOKED)
        evidence = self.store.verify_stream(lease.stream_id)[-1]
        self.assertEqual(evidence.actor_id, "recovery")
        self.assertEqual(evidence.payload["fence_evidence_digest"], self.fence_digest)
        next_lease = self.acquire(replace(self.scope, effect_id="effect-2", execution_id="execution-2"))
        self.assertEqual(next_lease.epoch, 2)
        with self.assertRaises(WorkspaceLeaseError):
            self.leases.require_active(lease)

    def test_unknown_blocks_new_owners_until_explicit_fence_evidence(self):
        lease = self.acquire()
        unknown = self.leases.commit(self.leases.plan_mark_unknown(lease, reason_code="worker_ack_lost"))
        self.assertEqual(unknown.status, LeaseStatus.UNKNOWN)
        with self.assertRaises(WorkspaceLeaseError):
            self.leases.plan_acquire(replace(self.scope, effect_id="next"), owner_id=str(uuid4()))
        with self.assertRaises(WorkspaceLeaseError):
            self.leases.plan_renew(lease)
        with self.assertRaises(WorkspaceLeaseError):
            self.leases.plan_release(lease, fence_evidence_digest=self.fence_digest)
        revoked = self.leases.commit(self.leases.plan_revoke(
            unknown, actor_id="recovery", fence_evidence_digest=self.fence_digest,
        ))
        self.assertEqual(revoked.status, LeaseStatus.REVOKED)

    def test_released_epoch_allows_only_new_effects_and_preserves_history(self):
        first = self.acquire()
        released = self.release(first)
        self.assertEqual(released.status, LeaseStatus.RELEASED)
        self.assertEqual(self.store.verify_stream(first.stream_id)[-1].payload["fence_evidence_digest"], self.fence_digest)
        with self.assertRaises(WorkspaceLeaseError):
            self.leases.plan_acquire(self.scope, owner_id=str(uuid4()))
        second = self.acquire(replace(self.scope, effect_id="effect-2", execution_id="execution-2"))
        self.release(second)
        # Even after another full owner epoch, an earlier effect cannot replay.
        with self.assertRaises(WorkspaceLeaseError):
            self.leases.plan_acquire(self.scope, owner_id=str(uuid4()))
        third = self.acquire(replace(self.scope, effect_id="effect-3", execution_id="execution-3"))
        self.assertEqual(third.epoch, 3)

    def test_release_and_revoke_require_bounded_fence_digest_evidence(self):
        lease = self.acquire()
        for evidence in (None, "", "z" * 64, "c" * 63, "sha256:" + self.fence_digest):
            with self.subTest(evidence=evidence):
                with self.assertRaises(ValueError):
                    self.leases.plan_release(lease, fence_evidence_digest=evidence)
        self.clock.advance(30)
        with self.assertRaises(ValueError):
            self.leases.plan_revoke(lease, actor_id="recovery", fence_evidence_digest="bad")
        self.assertEqual(len(self.store.verify_stream(lease.stream_id)), 1)

    def test_invalid_ttl_owner_and_clock_fail_before_any_write(self):
        for ttl in (True, False, None, "30", 0, -1, 0.5, 301, float("nan"), float("inf"), 10**1000):
            with self.subTest(ttl=ttl):
                with self.assertRaises(ValueError):
                    self.leases.plan_acquire(self.scope, owner_id=self.owner, ttl_seconds=ttl)
        for owner in ("", "host", "ABCDEF01-1234-4567-89ab-0123456789ab", None):
            with self.subTest(owner=owner):
                with self.assertRaises(ValueError):
                    self.leases.plan_acquire(self.scope, owner_id=owner)
        self.clock.now = self.clock.now.replace(tzinfo=None)
        with self.assertRaises(ValueError):
            self.leases.plan_acquire(self.scope, owner_id=self.owner)
        self.assertEqual(self.store.verify_stream(self.leases.stream_id(self.scope.workspace_digest)), ())

    def test_clock_rollback_and_nonextending_heartbeat_are_rejected(self):
        lease = self.acquire()
        with self.assertRaises(WorkspaceLeaseError):
            self.leases.plan_renew(lease)
        self.clock.advance(10)
        current = self.leases.renew(lease)
        self.clock.advance(-1)
        with self.assertRaises(WorkspaceLeaseError):
            self.leases.require_active(current)
        with self.assertRaises(WorkspaceLeaseError):
            self.leases.plan_renew(current)
        with self.assertRaises(WorkspaceLeaseError):
            self.leases.plan_release(current, fence_evidence_digest=self.fence_digest)

    def test_valid_hash_chain_with_malformed_lease_history_fails_closed(self):
        import json

        original = self.acquire()
        self.clock.advance(1)
        plan = self.leases.plan_renew(original)
        payload = json.loads(canonical_json(plan.event.payload))
        payload["owner_id"] = str(uuid4())
        self.store.append(
            stream_id=original.stream_id, event_type=plan.event.event_type,
            actor_id=payload["owner_id"], payload=payload,
            expected_previous_hash=plan.expected_heads[original.stream_id],
        )
        self.assertEqual(len(self.store.verify_stream(original.stream_id)), 2)
        with self.assertRaises(WorkspaceLeaseError):
            self.leases.read(self.scope.workspace_digest)


if __name__ == "__main__":
    unittest.main()
