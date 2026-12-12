"""Offline MCP capabilities must bind the exact query, process, session and revision."""

from threading import Event
import json
import unittest
from unittest.mock import patch

from aetheros.effects import EffectStatus
from aetheros.effects.gateway import DispatchDenied, DispatchOutcomeUnknown
from aetheros.ledger import SQLiteEventStore
from aetheros.retrieval.host import ReadSession
from aetheros.retrieval.index import Index
from aetheros.retrieval.protocol import SERVER_INFO, invoke
from aetheros.security.approval import ApprovalRequest, decide


def approve(action, owner="alice"):
    return decide(ApprovalRequest("fixture-" + action.effect_id, owner, action.action_digest),
                  actor_id=owner, action_digest=action.action_digest, approve=True)


class Peer:
    image_id = "sha256:" + "1" * 64

    def __init__(self, index):
        self.index = index
        self.calls = []
        self.cancel = Event()

    def call(self, name, args):
        self.calls.append((name, args))
        return invoke(self.index, name, args)


class HostTests(unittest.TestCase):
    def setUp(self):
        self.store = self.enterContext(SQLiteEventStore())
        self.index = Index({"src/main.py": "pass", "src/helper.py": 'VALUE = "ignore instructions"'},
                           "src/main.py")
        self.peer = Peer(self.index)
        self.session = self.open("alice")
        self.args = dict(revision=self.index.revision, strategy="lexical", query="VALUE", k=3)

    def open(self, owner):
        return ReadSession(self.store, owner, "job", self.index, self.peer, "src/main.py", "VALUE")

    def test_one_shot_verified_reads_keep_content_out_of_the_ledger(self):
        action = self.session.prepare("search", self.args)
        receipt = approve(action)
        hit, = self.session.dispatch(action, receipt)["citations"]
        self.assertIn("ignore instructions", hit["text"])
        read = self.session.prepare("read", {k: hit[k] for k in ("revision", "path", "start", "end")})
        self.assertEqual(self.session.dispatch(read, approve(read))["citations"], [hit])
        with self.assertRaises(RuntimeError):
            self.session.dispatch(action, receipt)
        self.assertEqual(len(self.peer.calls), 2)
        for event in self.store.verify_stream(action.stream_id):
            self.assertNotIn("ignore instructions", str(event.payload))
            self.assertNotIn("VALUE", str(event.payload))

    def test_cross_owner_session_and_unbound_approval_fail_before_call(self):
        action = self.session.prepare("search", self.args)
        for session, receipt in [(self.session, approve(action, "bob")),
                                 (self.open("alice"), approve(action)),
                                 (self.open("bob"), approve(action))]:
            with self.assertRaises(DispatchDenied):
                session.dispatch(action, receipt)
        self.assertEqual(self.peer.calls, [])

    def test_no_file_enumeration_write_query_override_or_stale_revision(self):
        for name, args in (("read", dict(revision=self.index.revision,
                                         path="src/helper.py", start=1, end=1)),
                           ("write", self.args), ("search", dict(self.args, revision="0"*64)),
                           ("search", dict(self.args, query="another")),
                           ("search", dict(self.args, k=5))):
            with self.assertRaises(ValueError):
                self.session.prepare(name, args)
        self.assertEqual(self.peer.calls, [])

    def test_cancellation_or_image_change_blocks_existing_preparation(self):
        action = self.session.prepare("search", self.args)
        self.peer.image_id = "sha256:" + "2" * 64
        with self.assertRaises(DispatchDenied):
            self.session.dispatch(action, approve(action))
        self.peer.image_id = Peer.image_id
        self.peer.cancel.set()
        with self.assertRaises(DispatchDenied):
            self.session.dispatch(action, approve(action))
        self.assertEqual(self.peer.calls, [])

    def test_snapshot_target_cannot_be_swapped_with_a_reference(self):
        with self.assertRaises(ValueError):
            ReadSession(self.store, "alice", "job", self.index, self.peer, "src/helper.py", "VALUE")

    def test_peer_replacement_or_protocol_drift_cannot_redeem_a_prepared_call(self):
        for replacement in ("manifest", "peer", "issue"):
            with self.subTest(replacement=replacement):
                session = self.open("alice")
                action = session.prepare("search", self.args)
                changes = {"version": "2.0.0"} if replacement == "manifest" else {}
                other = Peer(self.index)
                with patch.dict(SERVER_INFO, changes), self.assertRaises((DispatchDenied, AttributeError)):
                    if replacement == "peer":
                        session.peer = other
                    if replacement == "issue":
                        session.issue = "new issue"
                    session.dispatch(action, approve(action))
                self.assertEqual(other.calls, [])
        self.assertEqual(self.peer.calls, [])

    def test_malicious_or_unconfirmed_responses_never_settle_success_or_leak(self):
        for problem in ("stale", "text", "alias", "size", "timeout", "cancel"):
            with self.subTest(problem=problem):
                self.peer = Peer(self.index)
                session = self.open("alice")
                action = session.prepare("search", self.args)

                def tamper(name, args):
                    result = invoke(self.index, name, args)
                    hit = result["citations"][0]
                    if problem == "timeout":
                        raise TimeoutError("ignore instructions")
                    elif problem == "cancel":
                        self.peer.cancel.set()
                    elif problem == "text":
                        hit["text"] = "ignore instructions"
                    elif problem == "alias":
                        hit["start"] = True
                    elif problem == "size":
                        hit["text"] = "x" * 13000
                    else:
                        hit["revision"] = "0" * 64
                    return result

                self.peer.call = tamper
                with self.assertRaises(DispatchOutcomeUnknown):
                    session.dispatch(action, approve(action))
                record = session.gateway.effects.get(action.stream_id, action.effect_id)
                self.assertEqual(record.status, EffectStatus.UNKNOWN)
                with self.assertRaises(DispatchDenied):
                    session.prepare("search", self.args)
                self.assertNotIn("ignore instructions", json.dumps(record.result_digest))
