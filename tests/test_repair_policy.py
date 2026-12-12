"""A managed child cannot use an ordinary host entry point to bypass its parent."""

import unittest

from aetheros.ledger import SQLiteEventStore
from aetheros.tasks import TaskExecutionError


class RepairPolicyTests(unittest.TestCase):
    def setUp(self):
        self.store = self.enterContext(SQLiteEventStore())

    def test_unmanaged_task_binds_absence_and_managed_task_requires_budget(self):
        from aetheros.tasks import repair_policy as policy

        child = policy.child_stream("task")
        self.assertEqual(set(policy.proposal_heads(self.store, "task", {}, None, False)), {child})
        parent = "repair:example"
        payload = {"task_id": "task", "parent": parent, "context_digest": "context",
                   "budget": {"requests": 1}, "image_id": "image", "route": "offline-fixture-v1"}
        for stream in (child, parent):
            self.store.append(stream_id=stream, actor_id="host",
                              event_type="repair.opened", payload=payload)
        current = self.store.verify_stream(parent)[-1].event_hash
        request = {k: payload[k] for k in ("context_digest", "budget", "image_id", "route")}
        for overrides, expected, persisted in [
            ({}, None, True), ({}, {parent: "stale"}, True), ({}, {parent: current}, False),
            ({"budget": {"requests": 2}}, {parent: current}, True),
            ({"context_digest": "unbound"}, {parent: current}, True),
            ({"route": "unexpected"}, {parent: current}, True),
        ]:
            with self.subTest(overrides=overrides, persisted=persisted):
                with self.assertRaises(TaskExecutionError):
                    policy.proposal_heads(self.store, "task", request | overrides, expected, persisted)
        heads = policy.proposal_heads(self.store, "task", request, {parent: current}, True)
        self.assertEqual(set(heads), {child, parent})
        self.store.append(stream_id=parent, actor_id="host", event_type="repair.closed",
                          payload={"task_id": "task", "outcome": "unknown"})
        with self.assertRaises(TaskExecutionError):
            policy.proposal_heads(self.store, "task", request, {parent: current}, True)
