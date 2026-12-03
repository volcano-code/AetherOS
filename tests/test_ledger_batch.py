"""Atomic ledger transactions over the exact task and effect snapshots."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

from aetheros.ledger import (
    ConcurrentAppendError,
    EventAppend,
    GENESIS_HASH,
    SQLiteEventStore,
)
from aetheros.ledger.models import build_event


class LedgerBatchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.database = Path(temporary.name) / "ledger.sqlite"
        self.store = SQLiteEventStore(self.database)
        self.addCleanup(self.store.close)

    @staticmethod
    def request(stream, kind="test.recorded", *, event_id=None, actor="host", payload=None):
        return EventAppend(stream, kind, actor, payload or {"value": kind}, event_id)

    def test_interleaved_streams_commit_and_reopen_with_valid_hash_chains(self):
        requests = (
            self.request("task", "task.created"),
            self.request("effect", "effect.intent_recorded"),
            self.request("task", "workspace.review_artifact_saved"),
            self.request("task", "task.state_changed"),
        )
        result = self.store.append_batch(
            requests, expected_heads={"task": GENESIS_HASH, "effect": GENESIS_HASH}
        )
        self.assertEqual([event.stream_id for event in result], ["task", "effect", "task", "task"])
        self.assertEqual([event.sequence for event in result], [1, 1, 2, 3])
        self.assertEqual(result[2].previous_hash, result[0].event_hash)
        self.assertEqual(result[3].previous_hash, result[2].event_hash)
        with SQLiteEventStore(self.database) as reopened:
            self.assertEqual(reopened.verify_stream("task"), (result[0], result[2], result[3]))
            self.assertEqual(reopened.verify_stream("effect"), (result[1],))

    def test_request_copies_and_deep_freezes_caller_payload(self):
        payload = {"nested": {"items": ["reviewed"]}}
        request = self.request("task", payload=payload)
        payload["nested"]["items"].append("unreviewed")
        with self.assertRaises(TypeError):
            request.payload["nested"]["new"] = True
        result = self.store.append_batch((request,), expected_heads={"task": GENESIS_HASH})
        self.assertEqual(result[0].payload["nested"]["items"], ("reviewed",))

    def test_every_written_stream_requires_an_explicit_head(self):
        with self.assertRaises(ValueError):
            self.store.append_batch(
                (self.request("task"), self.request("effect")),
                expected_heads={"task": GENESIS_HASH},
            )
        self.assertEqual(self.store.verify_stream("task"), ())
        self.assertEqual(self.store.verify_stream("effect"), ())

    def test_stale_read_only_guard_prevents_all_writes(self):
        intent = self.store.append(
            stream_id="effect", event_type="effect.intent_recorded", actor_id="host", payload={}
        )
        with SQLiteEventStore(self.database) as other:
            other.append(
                stream_id="effect", event_type="effect.permit_issued", actor_id="owner", payload={},
                expected_previous_hash=intent.event_hash,
            )
        with self.assertRaises(ConcurrentAppendError):
            self.store.append_batch(
                (self.request("task", "task.state_changed"),),
                expected_heads={"task": GENESIS_HASH, "effect": intent.event_hash},
            )
        self.assertEqual(self.store.verify_stream("task"), ())
        self.assertEqual(len(self.store.verify_stream("effect")), 2)

    def test_matching_read_only_guard_is_checked_without_writing_to_its_stream(self):
        intent = self.store.append(
            stream_id="effect", event_type="effect.intent_recorded", actor_id="host", payload={}
        )
        self.store.append_batch(
            (self.request("task"),),
            expected_heads={"task": GENESIS_HASH, "effect": intent.event_hash},
        )
        self.assertEqual(self.store.verify_stream("effect"), (intent,))
        self.assertEqual(len(self.store.verify_stream("task")), 1)

    def test_duplicate_event_id_rolls_back_earlier_inserts_across_streams(self):
        existing = self.store.append(
            stream_id="history", event_type="original", actor_id="host", payload={},
            event_id="already-used",
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.append_batch(
                (
                    self.request("task"),
                    self.request("effect"),
                    self.request("task", event_id="already-used"),
                ),
                expected_heads={"task": GENESIS_HASH, "effect": GENESIS_HASH},
            )
        self.assertEqual(self.store.verify_stream("history"), (existing,))
        self.assertEqual(self.store.verify_stream("task"), ())
        self.assertEqual(self.store.verify_stream("effect"), ())

    def test_invalid_later_event_rolls_back_the_entire_batch(self):
        with self.assertRaises(ValueError):
            self.store.append_batch(
                (self.request("task"), self.request("effect", actor="")),
                expected_heads={"task": GENESIS_HASH, "effect": GENESIS_HASH},
            )
        self.assertEqual(self.store.verify_stream("task"), ())
        self.assertEqual(self.store.verify_stream("effect"), ())

    def test_interrupt_rolls_back_and_releases_transaction_for_a_later_writer(self):
        calls = 0

        def interrupted_build(**kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise KeyboardInterrupt()
            return build_event(**kwargs)

        with patch("aetheros.ledger.store.build_event", side_effect=interrupted_build):
            with self.assertRaises(KeyboardInterrupt):
                self.store.append_batch(
                    (self.request("task"), self.request("effect")),
                    expected_heads={"task": GENESIS_HASH, "effect": GENESIS_HASH},
                )
        self.assertEqual(self.store.verify_stream("task"), ())
        self.assertEqual(self.store.verify_stream("effect"), ())
        with SQLiteEventStore(self.database) as other:
            result = other.append_batch(
                (self.request("task"),), expected_heads={"task": GENESIS_HASH}
            )
        self.assertEqual(result[0].sequence, 1)

    def test_competing_connections_commit_exactly_one_complete_batch(self):
        barrier = Barrier(2)
        with SQLiteEventStore(self.database) as other:
            def compete(store, marker):
                barrier.wait(timeout=5)
                try:
                    store.append_batch(
                        (
                            self.request("task", payload={"winner": marker}),
                            self.request("effect", payload={"winner": marker}),
                            self.request("task", payload={"winner": marker}),
                        ),
                        expected_heads={"task": GENESIS_HASH, "effect": GENESIS_HASH},
                    )
                    return marker
                except ConcurrentAppendError:
                    return None

            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = (
                    pool.submit(compete, self.store, "first"),
                    pool.submit(compete, other, "second"),
                )
                outcomes = [future.result(timeout=10) for future in futures]
        winners = [outcome for outcome in outcomes if outcome is not None]
        self.assertEqual(len(winners), 1)
        task_events = self.store.verify_stream("task")
        effect_events = self.store.verify_stream("effect")
        self.assertEqual(len(task_events), 2)
        self.assertEqual(len(effect_events), 1)
        self.assertEqual({event.payload["winner"] for event in (*task_events, *effect_events)},
                         {winners[0]})


if __name__ == "__main__":
    unittest.main()
