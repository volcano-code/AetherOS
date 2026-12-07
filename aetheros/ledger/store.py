"""SQLite append-only event store with per-stream hash-chain verification."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import json
import sqlite3
import threading
from typing import Any, TypeVar
from uuid import uuid4

from .models import LedgerEvent, build_event, canonical_json, freeze_json, verify_event

T = TypeVar("T")
GENESIS_HASH = "0" * 64


class ConcurrentAppendError(RuntimeError):
    """Raised when another writer appended after a caller read the stream."""


class LedgerIntegrityError(RuntimeError):
    """Raised when a stream is incomplete or its recorded hashes do not verify."""


class LedgerDeadlineError(RuntimeError):
    """The caller's authority expired before the batch acquired admission."""


@dataclass(frozen=True, slots=True)
class EventAppend:
    """An immutable event request for a multi-stream ledger transaction.

    Sequence numbers and hashes are assigned by the store while holding its
    database write transaction. Callers supply the heads of the exact snapshots
    from which they made the decision; payloads cannot change after construction.
    """

    stream_id: str
    event_type: str
    actor_id: str
    payload: Mapping[str, Any]
    event_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.payload, Mapping):
            raise TypeError("event payload must be a mapping")
        safe_payload = freeze_json(self.payload)
        # Reject non-finite JSON values before any transaction can be opened.
        canonical_json(safe_payload)
        object.__setattr__(self, "payload", safe_payload)


class SQLiteEventStore:
    """Small stdlib event store. External side effects are never run in this class."""

    def __init__(self, database: str | Path = ":memory:") -> None:
        self.database = str(database)
        self._lock = threading.RLock()
        self._connection = sqlite3.connect(
            self.database,
            timeout=30,
            isolation_level=None,
            check_same_thread=False,
        )
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        if self.database != ":memory:":
            self._connection.execute("PRAGMA journal_mode = WAL")
            self._connection.execute("PRAGMA synchronous = FULL")
        self._connection.execute(
            """
            CREATE TABLE IF NOT EXISTS ledger_events (
                stream_id TEXT NOT NULL,
                sequence INTEGER NOT NULL,
                event_id TEXT NOT NULL UNIQUE,
                event_type TEXT NOT NULL,
                occurred_at TEXT NOT NULL,
                actor_id TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                previous_hash TEXT NOT NULL,
                event_hash TEXT NOT NULL,
                PRIMARY KEY (stream_id, sequence)
            )
            """
        )

    def append(
        self,
        *,
        stream_id: str,
        event_type: str,
        actor_id: str,
        payload: dict[str, Any],
        event_id: str | None = None,
        expected_previous_hash: str | None = None,
    ) -> LedgerEvent:
        event_id = event_id or str(uuid4())
        with self._lock:
            cursor = self._connection.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            try:
                last = cursor.execute(
                    "SELECT sequence, event_hash FROM ledger_events WHERE stream_id = ? ORDER BY sequence DESC LIMIT 1",
                    (stream_id,),
                ).fetchone()
                sequence = 1 if last is None else int(last["sequence"]) + 1
                previous_hash = GENESIS_HASH if last is None else str(last["event_hash"])
                if expected_previous_hash is not None and previous_hash != expected_previous_hash:
                    raise ConcurrentAppendError("stream changed since the transition was evaluated")
                event = build_event(
                    stream_id=stream_id,
                    sequence=sequence,
                    event_id=event_id,
                    event_type=event_type,
                    actor_id=actor_id,
                    payload=payload,
                    previous_hash=previous_hash,
                )
                cursor.execute(
                    """INSERT INTO ledger_events
                    (stream_id, sequence, event_id, event_type, occurred_at, actor_id,
                     payload_json, previous_hash, event_hash)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        event.stream_id,
                        event.sequence,
                        event.event_id,
                        event.event_type,
                        event.occurred_at,
                        event.actor_id,
                        canonical_json(event.payload),
                        event.previous_hash,
                        event.event_hash,
                    ),
                )
                cursor.execute("COMMIT")
                return event
            except Exception:
                cursor.execute("ROLLBACK")
                raise

    def append_batch(
        self,
        events: Sequence[EventAppend],
        *,
        expected_heads: Mapping[str, str],
        not_after: datetime | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> tuple[LedgerEvent, ...]:
        """Append all events atomically against explicit initial stream heads.

        Every written stream must have an expected head. Additional heads are
        read-only guards, useful when a task transition depends on an effect
        still having the same state. All guards are checked after acquiring the
        SQLite write transaction, before inserting any events. Repeated writes
        to a stream advance its hash chain in the supplied event order.

        No external operation runs in this transaction. A private artifact must
        be made durable before a batch may reference it; a rolled-back batch can
        therefore leave an unreferenced artifact, never an authorized effect.
        A deadline is checked after acquiring the write transaction and guards,
        so waiting for a SQLite lock cannot admit an already expired approval.
        The optional clock is trusted host code and must perform no I/O.
        """
        if not isinstance(events, Sequence) or isinstance(events, (str, bytes)):
            raise TypeError("events must be a sequence of EventAppend requests")
        requests = tuple(events)
        if not requests or not all(isinstance(event, EventAppend) for event in requests):
            raise ValueError("an atomic batch requires one or more EventAppend requests")
        if not isinstance(expected_heads, Mapping):
            raise TypeError("expected_heads must be a mapping")
        heads = dict(expected_heads)
        for stream_id, expected in heads.items():
            if not isinstance(stream_id, str) or not stream_id.strip():
                raise ValueError("expected stream identifiers must be non-empty strings")
            if (
                not isinstance(expected, str) or len(expected) != 64
                or any(character not in "0123456789abcdef" for character in expected)
            ):
                raise ValueError("expected heads must be lowercase SHA-256 digests")
        if any(event.stream_id not in heads for event in requests):
            raise ValueError("every written stream requires an explicit expected head")
        if not_after is not None and (
            not isinstance(not_after, datetime) or not_after.tzinfo is None
            or not_after.utcoffset() is None
        ):
            raise ValueError("batch deadline must be an aware datetime")
        if clock is not None and (not callable(clock) or not_after is None):
            raise ValueError("a batch clock requires an explicit deadline")

        with self._lock:
            cursor = self._connection.cursor()
            try:
                cursor.execute("BEGIN IMMEDIATE")
                try:
                    positions: dict[str, tuple[int, str]] = {}
                    for stream_id, expected in heads.items():
                        last = cursor.execute(
                            "SELECT sequence, event_hash FROM ledger_events "
                            "WHERE stream_id = ? ORDER BY sequence DESC LIMIT 1",
                            (stream_id,),
                        ).fetchone()
                        previous_hash = GENESIS_HASH if last is None else str(last["event_hash"])
                        if previous_hash != expected:
                            raise ConcurrentAppendError(
                                "stream changed since the batch was evaluated"
                            )
                        positions[stream_id] = (
                            1 if last is None else int(last["sequence"]) + 1,
                            previous_hash,
                        )
                    if not_after is not None:
                        now = clock() if clock is not None else datetime.now(timezone.utc)
                        if (
                            not isinstance(now, datetime) or now.tzinfo is None
                            or now.utcoffset() is None
                        ):
                            raise ValueError("batch clock must return an aware datetime")
                        if now >= not_after:
                            raise LedgerDeadlineError("batch authority expired before admission")
                    appended = []
                    for request in requests:
                        sequence, previous_hash = positions[request.stream_id]
                        event = build_event(
                            stream_id=request.stream_id,
                            sequence=sequence,
                            event_id=request.event_id or str(uuid4()),
                            event_type=request.event_type,
                            actor_id=request.actor_id,
                            payload=request.payload,
                            previous_hash=previous_hash,
                        )
                        cursor.execute(
                            """INSERT INTO ledger_events
                            (stream_id, sequence, event_id, event_type, occurred_at, actor_id,
                             payload_json, previous_hash, event_hash)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                            (
                                event.stream_id, event.sequence, event.event_id,
                                event.event_type, event.occurred_at, event.actor_id,
                                canonical_json(event.payload), event.previous_hash,
                                event.event_hash,
                            ),
                        )
                        appended.append(event)
                        positions[event.stream_id] = (event.sequence + 1, event.event_hash)
                    cursor.execute("COMMIT")
                    return tuple(appended)
                except BaseException:
                    if self._connection.in_transaction:
                        cursor.execute("ROLLBACK")
                    raise
            finally:
                cursor.close()

    def read_stream(self, stream_id: str) -> tuple[LedgerEvent, ...]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM ledger_events WHERE stream_id = ? ORDER BY sequence ASC",
                (stream_id,),
            ).fetchall()
        return tuple(
            LedgerEvent(
                stream_id=row["stream_id"],
                sequence=int(row["sequence"]),
                event_id=row["event_id"],
                event_type=row["event_type"],
                occurred_at=row["occurred_at"],
                actor_id=row["actor_id"],
                payload=freeze_json(json.loads(row["payload_json"])),
                previous_hash=row["previous_hash"],
                event_hash=row["event_hash"],
            )
            for row in rows
        )

    def verify_stream(self, stream_id: str) -> tuple[LedgerEvent, ...]:
        try:
            events = self.read_stream(stream_id)
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise LedgerIntegrityError(f"stream {stream_id!r}: invalid stored event encoding: {exc}") from exc
        previous_hash = GENESIS_HASH
        for expected_sequence, event in enumerate(events, start=1):
            try:
                verify_event(event, previous_hash, expected_sequence)
            except (TypeError, ValueError) as exc:
                raise LedgerIntegrityError(f"stream {stream_id!r}: {exc}") from exc
            previous_hash = event.event_hash
        return events

    def replay(self, stream_id: str, reducer: Callable[[T, LedgerEvent], T], initial: T) -> T:
        state = initial
        for event in self.verify_stream(stream_id):
            state = reducer(state, event)
        return state

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def __enter__(self) -> "SQLiteEventStore":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
