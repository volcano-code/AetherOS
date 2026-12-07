"""A blocking database lock must not bypass approval authority expiration."""

from datetime import datetime, timedelta, timezone
import unittest

from aetheros.ledger import EventAppend, GENESIS_HASH, LedgerDeadlineError, SQLiteEventStore


class LedgerDeadlineTests(unittest.TestCase):
    def setUp(self):
        self.store = SQLiteEventStore()
        self.deadline = datetime(2030, 1, 1, tzinfo=timezone.utc)
        self.events = (EventAppend("decision", "decided", "owner", {}),
                       EventAppend("audit", "authenticated", "owner", {}))
        self.heads = {"decision": GENESIS_HASH, "audit": GENESIS_HASH}

    def tearDown(self):
        self.store.close()

    def test_deadline_checked_inside_acquired_write_transaction_and_rolls_back_all(self):
        def after_lock():
            self.assertTrue(self.store._connection.in_transaction)
            return self.deadline

        with self.assertRaises(LedgerDeadlineError):
            self.store.append_batch(self.events, expected_heads=self.heads,
                                    not_after=self.deadline, clock=after_lock)
        self.assertEqual(self.store.read_stream("decision"), ())
        self.assertEqual(self.store.read_stream("audit"), ())
        self.assertFalse(self.store._connection.in_transaction)
        # A failed admission leaves the store usable and no partially advanced head.
        result = self.store.append_batch(self.events, expected_heads=self.heads,
                                        not_after=self.deadline,
                                        clock=lambda: self.deadline - timedelta(microseconds=1))
        self.assertEqual(len(result), 2)

    def test_invalid_deadline_or_clock_cannot_append(self):
        for deadline, clock in (("tomorrow", None), (datetime(2030, 1, 1), None),
                                (None, lambda: self.deadline),
                                (self.deadline, lambda: datetime(2030, 1, 1))):
            with self.subTest(deadline=deadline), self.assertRaises(ValueError):
                self.store.append_batch(self.events, expected_heads=self.heads,
                                        not_after=deadline, clock=clock)
            self.assertEqual(self.store.read_stream("decision"), ())
            self.assertEqual(self.store.read_stream("audit"), ())


if __name__ == "__main__":
    unittest.main()
