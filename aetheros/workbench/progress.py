"""Workbench runtime observations. Never used to choose candidates or approve work."""

from collections import OrderedDict
from copy import deepcopy
from threading import Lock
from time import monotonic_ns, time_ns
from uuid import uuid4

from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint, hashes
from aetheros.history.snapshot import digest
from . import vector_index


class Cancelled(Exception):
    """The next effect must not begin."""


class SessionIndex:
    """Reuse exact rankings in memory. Persist only content-addressed document embeddings.

    The profile identity covers weights, encoder options, worker code and representation.
    An index from another revision cannot warm either tier of this workbench cache.
    """

    def __init__(self, encode=None, path=None):
        self.backend = vector_index.VectorIndex(encode, path)
        self.encode = self.backend.encode
        self.namespace = self.backend.namespace
        self.checkpoint = None
        self.results = OrderedDict()
        self.lock = Lock()

    def _batch(self, raw):
        if self.checkpoint:
            self.checkpoint()
        return self.encode(raw)

    def score(self, repo, issue):
        require(
            type(issue) is str and issue.strip() and len(issue.encode()) <= 2048,
            "invalid search query",
        )
        with self.lock:
            scope = fingerprint([self.namespace, repo.key, hashes(repo.files)])
            keys, _ = vector_index.documents(repo, self.namespace)
            docs = fingerprint(keys)
            query = digest(issue.encode())
            key = fingerprint([scope, docs, query])
            if key in self.results:
                cached, stamp = self.results[key]
                require(stamp == fingerprint([key, cached]), "corrupt search result")
                self.results.move_to_end(key)
                return dict(deepcopy(cached), batches=0, misses=0, hits=len(set(keys)))
            self.backend.encode = self._batch
            self.backend.namespace = scope
            result = self.backend.score(repo, issue)
            # The profile and evidence digest use the same canonical document schema
            # as a cold VectorIndex. Only cache addresses are snapshot-specific.
            result.update(profile=self.namespace, documents=docs)
            self.results[key] = (deepcopy(result), fingerprint([key, result]))
            if len(self.results) > 32:
                self.results.popitem(last=False)
            return result


class Timer:
    """Reservations live in the event stream. This object tracks the one active worker."""

    def __init__(self, job, action, prior):
        previous = (prior or job).get("timeline", [])
        now = time_ns() // 1_000_000
        self.wait = max(0, now - previous[-1]["finished_ms"]) if previous else 0
        self.action = action
        self.reservation = uuid4().hex
        self.stopping = False
        self.start = self.since = monotonic_ns()
        self.stage = "queue"
        self.records = []
        self.lock = Lock()

    def check(self):
        with self.lock:
            if self.stopping:
                raise Cancelled

    def stop(self):
        with self.lock:
            self.stopping = True

    def enter(self, stage):
        with self.lock:
            if self.stopping:
                raise Cancelled
            self._close(monotonic_ns())
            self.stage = stage

    def _close(self, now):
        if self.stage:
            self.records.append(dict(name=self.stage, elapsed_ms=(now - self.since) // 1_000_000))
        self.since = now

    def live(self):
        with self.lock:
            now = monotonic_ns()
            return dict(
                reservation=self.reservation,
                stage=self.stage,
                stopping=self.stopping,
                elapsed_ms=(now - self.start) // 1_000_000,
                stage_ms=(now - self.since) // 1_000_000,
            )

    def settle(self, job):
        with self.lock:
            now = monotonic_ns()
            self._close(now)
            action = self.action
            evidence = {}
            if job.get("attempts") and job.get("status") in (
                "review",
                "invalid",
                "located",
                "static_only",
            ):
                evidence = job["attempts"][-1].get("summary", {}).get("resolution") or {}
            cache = None
            if evidence:
                cache = (
                    "cold" if evidence["misses"] else "warm" if evidence["batches"] else "memory"
                )
            row = dict(
                reservation=self.reservation,
                action=action,
                outcome=job["status"],
                waiting_ms=self.wait,
                cache=cache,
                elapsed_ms=(now - self.start) // 1_000_000,
                stages=self.records,
                finished_ms=time_ns() // 1_000_000,
            )
            job.pop("progress", None)
            job.setdefault("timeline", []).append(row)
