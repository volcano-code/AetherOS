"""Exercise the real host and ledger with an in-process peer. No container is needed."""

from contextlib import contextmanager
import copy
import json
import unittest

from aetheros.effects.gateway import DispatchOutcomeUnknown, content_digest
from aetheros.ledger import SQLiteEventStore
from aetheros.retrieval.benchmark import load_cases
from aetheros.retrieval.index import Index
from aetheros.retrieval.protocol import invoke
from scripts.aetheros_retrieval import baseline, compare, replay


IMAGE = "sha256:" + "a" * 64


class TrialTests(unittest.TestCase):
    def setUp(self):
        self.store = self.enterContext(SQLiteEventStore())
        self.calls = []
        self.snapshots = []
        self.fail_at = None

    @contextmanager
    def peer(self, image_id, files, target, revision, cancel):
        index = Index(files, target)
        self.assertEqual(index.revision, revision)
        self.snapshots.append(revision)
        def run(name, args):
            self.calls.append(name)
            if len(self.calls) == self.fail_at:
                raise TimeoutError("PRIVATE_ERROR")
            return invoke(index, name, args)

        peer = type("Local", (), {})()
        peer.image_id, peer.cancel, peer.call = image_id, cancel, run
        yield peer

    def compare(self):
        return compare(self.store, IMAGE, "b" * 40, self.peer)

    def test_direct_replay_and_paired_read_coverage_without_source_or_gold_in_records(self):
        direct = baseline()
        self.assertEqual(direct["summary"]["fixed"]["returned"], 0)
        report = self.compare()
        self.assertEqual(report["metrics"], direct)
        self.assertEqual(replay(report), report["transport"])
        self.assertEqual(len(set(self.snapshots)), 10)
        self.assertEqual(self.calls.count("search"), 30)
        self.assertEqual(self.calls.count("read"), sum(r["ranked"] for r in direct["rows"]))
        self.assertEqual(len(self.calls), report["transport"]["matched"])
        raw = json.dumps(report)
        for case in load_cases():
            self.assertNotIn(case["issue"], raw)
            self.assertNotIn(case["explanation"], raw)
        self.assertEqual(self.store._connection.execute(
            "SELECT count(*) FROM ledger_events WHERE event_type = 'effect.settled'"
        ).fetchone()[0], len(self.calls))

    def test_mid_run_failure_keeps_unknown_in_original_ledger_and_aborts(self):
        self.fail_at = 3
        with self.assertRaises(DispatchOutcomeUnknown):
            self.compare()
        self.assertEqual(len(self.calls), 3)
        events = list(self.store._connection.execute("SELECT event_type,payload_json FROM ledger_events"))
        self.assertEqual(events[-1][0], "effect.unknown")
        self.assertNotIn("PRIVATE_ERROR", str([tuple(r) for r in events]))

    def test_resealed_omissions_tampered_sources_counts_timings_and_duplicate_permits_rejected(self):
        report = self.compare()
        for key in ("drop", "digest", "replay", "time", "precision", "median", "startup"):
            with self.subTest(key=key):
                edited = copy.deepcopy(report)
                logs = edited["records"]
                if key == "drop":
                    logs.pop()
                elif key == "digest":
                    logs[0]["result_sha256"] = "0" * 64
                elif key == "replay":
                    logs[0]["action_digest"] = logs[1]["action_digest"]
                elif key == "time":
                    logs[0]["direct_ns"] = True
                elif key == "precision":
                    edited["metrics"]["summary"]["lexical"]["precision"] = 1.0
                elif key == "median":
                    edited["transport"]["mcp_us"]["p50"] = 0
                else:
                    edited["startup_ns"].pop()
                del edited["sha256"]
                edited["sha256"] = content_digest(edited)
                with self.assertRaises(ValueError):
                    replay(edited)
