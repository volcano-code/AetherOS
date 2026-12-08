"""Durable grant generations, private schema validation, and atomic pin changes."""

from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from aetheros.capabilities import (
    CapabilityAdmissionError, CapabilityManifest, CapabilityRegistry, DurableCapabilityRegistry,
)
from aetheros.delivery.artifacts import DeliveryArtifactStore
from aetheros.effects.gateway import content_digest
from aetheros.ledger import ConcurrentAppendError, EventAppend, GENESIS_HASH, SQLiteEventStore
from aetheros.security.approval import ApprovalRequest, decide


class DurableCapabilityTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.database = self.root / "events.db"
        self.store = SQLiteEventStore(self.database)
        self.addCleanup(self.store.close)
        self.other_store = SQLiteEventStore(self.database)
        self.addCleanup(self.other_store.close)
        self.artifacts = DeliveryArtifactStore(self.root / "private")
        self.owner = "owner:alice"
        self.registry = DurableCapabilityRegistry(self.store, self.artifacts, owner_id=self.owner)
        self.other = DurableCapabilityRegistry(
            self.other_store, DeliveryArtifactStore(self.artifacts.root), owner_id=self.owner,
        )
        self.manifest = CapabilityManifest(
            "workspace-plugin", "1.0", network_hosts=("private-api.internal.example",),
            filesystem_read=("/sensitive/inputs/*",), filesystem_write=("private/results/report.md",),
            commands=("private-command --private-argument",), secrets=("PRIVATE_CREDENTIAL_LABEL",),
            model_access=True,
        )
        self.session = "session:one"

    def approval(self, request_id, *, manifest=None, digest=None, approve=True):
        digest = digest or f"sha256:{(manifest or self.manifest).digest}"
        return decide(
            ApprovalRequest(request_id, self.owner, digest), actor_id=self.owner,
            action_digest=digest, approve=approve,
        )

    def provision(self):
        self.registry.review(self.manifest, approval=self.approval("review:one"))
        return self.registry.pin(self.session, self.manifest)

    def snapshot(self):
        return self.registry.admission_snapshot(
            self.session, self.manifest.plugin_id, owner_id=self.owner,
        )

    def count(self):
        return self.store._connection.execute("SELECT COUNT(*) FROM ledger_events").fetchone()[0]

    def trust_events(self):
        return self.store.verify_stream(
            self.registry.trust_stream_id(self.manifest.plugin_id, self.manifest.digest),
        )

    def artifact_path(self):
        return self.artifacts.root / (self.trust_events()[0].payload["manifest_id"] + ".json")

    def test_fresh_connection_restores_exact_authority_without_writes(self):
        pin = self.provision()
        original, count = self.snapshot(), self.count()
        restored = self.other.admission_snapshot(
            self.session, self.manifest.plugin_id, owner_id=self.owner,
        )
        self.assertEqual(restored, original)
        self.assertEqual(self.other.require_pin(self.session, self.manifest.plugin_id), pin)
        with self.assertRaises(TypeError):
            restored.expected_heads["forged"] = GENESIS_HASH
        self.assertEqual(self.count(), count)

    def test_fresh_process_restores_without_review_or_pin_provisioning(self):
        self.provision()
        snapshot, count = self.snapshot(), self.count()
        code = """
import json, sys
from aetheros.capabilities import DurableCapabilityRegistry
from aetheros.delivery.artifacts import DeliveryArtifactStore
from aetheros.ledger import SQLiteEventStore
with SQLiteEventStore(sys.argv[1]) as ledger:
    registry = DurableCapabilityRegistry(ledger, DeliveryArtifactStore(sys.argv[2]), owner_id=sys.argv[3])
    snapshot = registry.admission_snapshot(sys.argv[4], sys.argv[5], owner_id=sys.argv[3])
    print(json.dumps({'digest':snapshot.binding_digest, 'heads':dict(snapshot.expected_heads)}))
"""
        result = subprocess.run(
            [sys.executable, "-c", code, str(self.database), str(self.artifacts.root), self.owner,
             self.session, self.manifest.plugin_id],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            "digest": snapshot.binding_digest, "heads": dict(snapshot.expected_heads),
        })
        self.assertEqual(self.count(), count)

    def test_permissions_remain_private_and_do_not_enter_ledger_or_wal(self):
        self.provision()
        artifact = self.artifact_path()
        self.assertEqual(stat.S_IMODE(artifact.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.artifacts.root.stat().st_mode), 0o700)
        ledger = b"".join(path.read_bytes() for path in self.root.glob("events.db*"))
        payload = json.loads(artifact.read_text())["payload"]["manifest"]
        self.assertEqual(payload, self.manifest.to_dict())
        for name in ("network_hosts", "filesystem_read", "filesystem_write", "commands", "secrets"):
            for value in payload[name]:
                self.assertNotIn(value.encode(), ledger)

    def test_unreviewed_and_denied_manifests_never_create_pins(self):
        with self.assertRaises(CapabilityAdmissionError):
            self.registry.pin(self.session, self.manifest)
        self.registry.review(self.manifest, approval=self.approval("denial", approve=False))
        with self.assertRaises(CapabilityAdmissionError):
            self.registry.pin(self.session, self.manifest)
        self.assertIsNone(self.registry.get_pin(self.session, self.manifest.plugin_id))
        self.assertEqual(self.count(), 2)

    def test_review_requires_final_typed_decision_by_exact_owner(self):
        valid = self.approval("review")
        candidates = [
            ApprovalRequest("pending", self.owner, valid.action_digest),
            replace(valid, user_id="another-owner"), replace(valid, decided_by="another-owner"),
            replace(valid, decided_by=None), replace(valid, action_digest="sha256:" + "0" * 64),
            replace(valid, status="approved"), replace(valid, status=[]), None,
        ]
        for approval in candidates:
            with self.subTest(approval=approval), self.assertRaises(CapabilityAdmissionError):
                self.registry.review(self.manifest, approval=approval)
        self.assertEqual(self.count(), 0)
        self.assertEqual(list(self.artifacts.root.iterdir()), [])

    def test_strict_bounded_manifest_validation_precedes_artifact_publication(self):
        candidates = [
            replace(self.manifest, model_access=1), replace(self.manifest, child_agents="false"),
            replace(self.manifest, plugin_id=" padded "), replace(self.manifest, version="1\n2"),
            replace(self.manifest, commands=tuple(f"command-{number}" for number in range(129))),
            replace(self.manifest, filesystem_read=("x" * 4097,)),
            replace(self.manifest, commands=tuple(f"{number:03d}" + "x" * 1024 for number in range(128))),
        ]
        for manifest in candidates:
            with self.subTest(manifest=manifest.version), self.assertRaises(CapabilityAdmissionError):
                self.registry.review(manifest, approval=self.approval("invalid", manifest=manifest))
        self.assertEqual(self.count(), 0)
        self.assertEqual(list(self.artifacts.root.iterdir()), [])

    def test_owner_rejection_precedes_any_private_or_ledger_read(self):
        self.provision()
        with (
            patch.object(self.store, "verify_stream", side_effect=AssertionError("unexpected read")),
            patch.object(self.artifacts, "load", side_effect=AssertionError("unexpected private read")),
            self.assertRaises(CapabilityAdmissionError),
        ):
            self.registry.admission_snapshot(self.session, self.manifest.plugin_id, owner_id="mallory")

    def test_other_owner_and_unambiguous_session_plugin_namespaces_are_isolated(self):
        self.provision()
        stranger = DurableCapabilityRegistry(self.store, self.artifacts, owner_id="owner:bob")
        self.assertIsNone(stranger.get_pin(self.session, self.manifest.plugin_id))
        self.assertNotEqual(
            self.registry.pin_stream_id("a:b", "c"), self.registry.pin_stream_id("a", "b:c"),
        )
        self.assertNotEqual(
            stranger.request_stream_id("review:one"), self.registry.request_stream_id("review:one"),
        )
        for session, plugin in (("other-session", self.manifest.plugin_id), (self.session, "other-plugin")):
            with self.assertRaises(CapabilityAdmissionError):
                self.registry.admission_snapshot(session, plugin, owner_id=self.owner)

    def test_same_version_changed_manifest_requires_separate_review_and_explicit_migration(self):
        pin = self.provision()
        changed = replace(self.manifest, network_hosts=("new.example",))
        with self.assertRaises(CapabilityAdmissionError):
            self.registry.pin(self.session, changed)
        self.registry.review(changed, approval=self.approval("review-changed", manifest=changed))
        with self.assertRaises(CapabilityAdmissionError):
            self.registry.pin(self.session, changed)
        self.assertEqual(self.registry.require_pin(self.session, self.manifest.plugin_id), pin)

    def test_identical_current_operations_are_read_only_and_globally_deduplicated(self):
        pin = self.provision()
        count, snapshot = self.count(), self.snapshot()
        with patch.object(self.artifacts, "save", side_effect=AssertionError("republished manifest")):
            self.registry.review(self.manifest, approval=self.approval("review:one"))
        self.assertEqual(self.registry.pin(self.session, self.manifest), pin)
        self.assertEqual(self.snapshot(), snapshot)
        self.assertEqual(self.count(), count)
        other_manifest = replace(self.manifest, plugin_id="other-plugin")
        with self.assertRaises(CapabilityAdmissionError):
            self.registry.review(other_manifest, approval=self.approval("review:one", manifest=other_manifest))
        with self.assertRaises(CapabilityAdmissionError):
            self.registry.revoke(self.manifest, request_id="review:one")
        self.assertEqual(self.count(), count)

    def test_revocation_is_fresh_and_old_review_request_cannot_reactivate_it(self):
        pin = self.provision()
        self.other.revoke(self.manifest, request_id="revocation")
        self.assertEqual(self.registry.get_pin(self.session, self.manifest.plugin_id), pin)
        with self.assertRaises(CapabilityAdmissionError):
            self.registry.require_pin(self.session, self.manifest.plugin_id)
        count = self.count()
        self.assertFalse(self.registry.revoke(self.manifest, request_id="revocation").approved)
        with self.assertRaises(CapabilityAdmissionError):
            self.registry.review(self.manifest, approval=self.approval("review:one"))
        self.assertEqual(self.count(), count)

    def test_denied_review_retires_old_pin_and_regrant_never_revives_it(self):
        self.provision()
        old = self.snapshot()
        self.other.review(self.manifest, approval=self.approval("deny", approve=False))
        self.other.review(self.manifest, approval=self.approval("regrant"))
        with self.assertRaises(CapabilityAdmissionError):
            self.snapshot()
        with self.assertRaises(CapabilityAdmissionError):
            self.registry.pin(self.session, self.manifest)
        digest = self.registry.migration_digest(self.session, self.manifest)
        approval = self.approval("migration", digest=digest)
        self.registry.migrate_pin(self.session, self.manifest, approval=approval)
        fresh = self.snapshot()
        self.assertEqual(old.pin, fresh.pin)
        self.assertNotEqual(old.binding_digest, fresh.binding_digest)
        count = self.count()
        self.registry.migrate_pin(self.session, self.manifest, approval=approval)
        self.assertEqual(self.count(), count)

    def test_new_review_request_supersedes_prior_grant_even_for_same_digest(self):
        self.provision()
        self.registry.review(self.manifest, approval=self.approval("new-review"))
        with self.assertRaises(CapabilityAdmissionError):
            self.snapshot()
        with self.assertRaises(CapabilityAdmissionError):
            self.registry.review(self.manifest, approval=self.approval("review:one"))
        self.assertEqual(len(self.trust_events()), 2)

    def test_generic_manifest_approval_cannot_migrate_session_pin(self):
        self.provision()
        with self.assertRaises(CapabilityAdmissionError):
            self.registry.migrate_pin(self.session, self.manifest, approval=self.approval("generic"))
        self.assertEqual(self.count(), 3)

    def test_migration_approval_is_specific_to_session_old_pin_and_target_grant(self):
        self.provision()
        self.registry.pin("second-session", self.manifest)
        target = replace(self.manifest, version="2.0")
        self.registry.review(target, approval=self.approval("target", manifest=target))
        approval = self.approval("migration", digest=self.registry.migration_digest(self.session, target))
        with self.assertRaises(CapabilityAdmissionError):
            self.registry.migrate_pin("second-session", target, approval=approval)
        self.other.review(target, approval=self.approval("new-target-generation", manifest=target))
        with self.assertRaises(CapabilityAdmissionError):
            self.registry.migrate_pin(self.session, target, approval=approval)
        self.assertEqual(self.snapshot().pin.manifest_digest, self.manifest.digest)

    def test_a_to_b_to_a_changes_binding_and_superseded_migration_cannot_replay(self):
        self.provision()
        first = self.snapshot()
        target = replace(self.manifest, version="2.0")
        self.registry.review(target, approval=self.approval("target", manifest=target))
        to_b = self.approval("to-b", digest=self.registry.migration_digest(self.session, target))
        self.registry.migrate_pin(self.session, target, approval=to_b)
        to_a = self.approval("to-a", digest=self.registry.migration_digest(self.session, self.manifest))
        self.registry.migrate_pin(self.session, self.manifest, approval=to_a)
        last, count = self.snapshot(), self.count()
        self.assertEqual(first.pin, last.pin)
        self.assertNotEqual(first.binding_digest, last.binding_digest)
        with self.assertRaises(CapabilityAdmissionError):
            self.registry.migrate_pin(self.session, target, approval=to_b)
        self.assertEqual(self.count(), count)

    def test_revocation_before_pin_commit_wins_and_leaves_no_pin_event(self):
        self.registry.review(self.manifest, approval=self.approval("review"))
        append = self.store.append_batch

        def race(events, **kwargs):
            self.other.revoke(self.manifest, request_id="race-revocation")
            return append(events, **kwargs)

        with patch.object(self.store, "append_batch", side_effect=race):
            with self.assertRaises(ConcurrentAppendError):
                self.registry.pin(self.session, self.manifest)
        self.assertIsNone(self.registry.get_pin(self.session, self.manifest.plugin_id))
        self.assertEqual(len(self.trust_events()), 2)

    def test_concurrent_review_guards_trust_and_rolls_back_losing_request(self):
        self.provision()
        append = self.store.append_batch

        def race(events, **kwargs):
            self.other.review(self.manifest, approval=self.approval("winning-review"))
            return append(events, **kwargs)

        with patch.object(self.store, "append_batch", side_effect=race):
            with self.assertRaises(ConcurrentAppendError):
                self.registry.review(self.manifest, approval=self.approval("losing-review"))
        self.assertEqual(len(self.trust_events()), 2)
        self.assertEqual(self.store.verify_stream(self.registry.request_stream_id("losing-review")), ())

    def test_request_id_collision_across_distinct_manifests_is_atomic(self):
        other_manifest = replace(self.manifest, plugin_id="another-plugin")
        append = self.store.append_batch

        def race(events, **kwargs):
            self.other.review(other_manifest, approval=self.approval("shared-id", manifest=other_manifest))
            return append(events, **kwargs)

        with patch.object(self.store, "append_batch", side_effect=race):
            with self.assertRaises(ConcurrentAppendError):
                self.registry.review(self.manifest, approval=self.approval("shared-id"))
        self.assertEqual(self.trust_events(), ())
        self.assertEqual(self.count(), 2)

    def test_migration_cas_includes_target_grant_and_preserves_old_pin(self):
        old_pin = self.provision()
        target = replace(self.manifest, version="2.0")
        self.registry.review(target, approval=self.approval("target", manifest=target))
        approval = self.approval("migration", digest=self.registry.migration_digest(self.session, target))
        append = self.store.append_batch

        def race(events, **kwargs):
            self.other.revoke(target, request_id="target-revoked")
            return append(events, **kwargs)

        with patch.object(self.store, "append_batch", side_effect=race):
            with self.assertRaises(ConcurrentAppendError):
                self.registry.migrate_pin(self.session, target, approval=approval)
        self.assertEqual(self.snapshot().pin, old_pin)
        self.assertEqual(self.store.verify_stream(self.registry.request_stream_id("migration")), ())

    def test_snapshot_guards_close_read_to_consumption_revocation_race(self):
        self.provision()
        snapshot = self.snapshot()
        self.other.revoke(self.manifest, request_id="revoked")
        with self.assertRaises(ConcurrentAppendError):
            self.store.append_batch(
                [EventAppend("consumer", "consumer.admitted", self.owner, {})],
                expected_heads={**snapshot.expected_heads, "consumer": GENESIS_HASH},
            )
        self.assertEqual(self.store.verify_stream("consumer"), ())

    def test_review_and_operation_receipt_rollback_together_on_insert_failure(self):
        self.store._connection.execute("""
            CREATE TRIGGER fail_capability_receipt BEFORE INSERT ON ledger_events
            WHEN NEW.event_type = 'capability.operation_recorded'
            BEGIN SELECT RAISE(ABORT, 'injected receipt failure'); END
        """)
        with self.assertRaises(sqlite3.IntegrityError):
            self.registry.review(self.manifest, approval=self.approval("review"))
        self.assertEqual(self.count(), 0)
        self.assertEqual(len(list(self.artifacts.root.glob("*.json"))), 1)
        self.store._connection.execute("DROP TRIGGER fail_capability_receipt")
        self.registry.review(self.manifest, approval=self.approval("review"))
        self.registry.pin(self.session, self.manifest)
        self.assertEqual(self.count(), 3)

    def test_missing_changed_or_public_manifest_artifact_denies_fresh_admission(self):
        self.provision()
        path = self.artifact_path()
        raw = path.read_bytes()
        path.chmod(0o644)
        with self.assertRaises(CapabilityAdmissionError):
            self.snapshot()
        path.chmod(0o600)
        path.write_bytes(raw.replace(b"private-api", b"altered-api"))
        with self.assertRaises(CapabilityAdmissionError):
            self.snapshot()
        path.unlink()
        with self.assertRaises(CapabilityAdmissionError):
            self.snapshot()
        self.assertEqual(self.count(), 3)

    def test_symlink_or_replaced_private_root_never_restores_authority(self):
        self.provision()
        path = self.artifact_path()
        saved = self.root / "saved.json"
        path.rename(saved)
        path.symlink_to(saved)
        with self.assertRaises(CapabilityAdmissionError):
            self.snapshot()
        path.unlink()
        saved.rename(path)
        original_root = self.root / "old-private"
        self.artifacts.root.rename(original_root)
        self.artifacts.root.mkdir(mode=0o700)
        with self.assertRaises(CapabilityAdmissionError):
            self.snapshot()

    def test_self_consistent_private_artifact_still_requires_closed_typed_manifest(self):
        self.registry.review(self.manifest, approval=self.approval("review"))
        event = self.trust_events()[0]
        receipt = self.store.verify_stream(self.registry.request_stream_id("review"))[0]
        path = self.artifact_path()
        original = json.loads(path.read_text())["payload"]
        cases = [
            original | {"extra": "unexpected"}, original | {"owner_id": "another-owner"},
            original | {"version": True}, original | {"kind": "unrelated_kind"},
            original | {"manifest": self.manifest.to_dict() | {"extra_permission": True}},
            original | {"manifest": self.manifest.to_dict() | {"model_access": 1}},
            original | {"manifest": self.manifest.to_dict() | {"network_hosts": ["z", "a"]}},
            original | {"manifest": self.manifest.to_dict() | {"filesystem_read": ["a", "a"]}},
            original | {"manifest": self.manifest.to_dict() | {"version": "2.0"}},
        ]
        for data in cases:
            with self.subTest(fields=set(data)):
                path.unlink()
                digest = self.artifacts.save(event.payload["manifest_id"], data)
                payload = dict(event.payload) | {"artifact_digest": digest}
                self.store._connection.execute("DELETE FROM ledger_events")
                self.store.append_batch([
                    EventAppend(event.stream_id, event.event_type, event.actor_id, payload, event.event_id),
                    EventAppend(receipt.stream_id, receipt.event_type, receipt.actor_id,
                                dict(receipt.payload) | {"target_payload_digest": content_digest(payload)}),
                ], expected_heads={event.stream_id: GENESIS_HASH, receipt.stream_id: GENESIS_HASH})
                with self.assertRaises(CapabilityAdmissionError):
                    self.registry.pin(self.session, self.manifest)
                self.assertEqual(self.count(), 2)

    def test_self_consistent_ledger_events_require_closed_schema_and_exact_owner(self):
        self.registry.review(self.manifest, approval=self.approval("review"))
        event = self.trust_events()[0]
        receipt = self.store.verify_stream(self.registry.request_stream_id("review"))[0]
        cases = [
            {"extra": "unexpected"}, {"version": True}, {"owner_id": "another-owner"},
            {"plugin_id": "another-plugin"}, {"plugin_version": "different"},
            {"reviewed_by": "another-owner"}, {"approved": 1},
            {"action_digest": "sha256:" + "f" * 64}, {"request_id": "different-request"},
        ]
        for mutation in cases:
            with self.subTest(mutation=mutation):
                payload = dict(event.payload) | mutation
                self.store._connection.execute("DELETE FROM ledger_events")
                self.store.append_batch([
                    EventAppend(event.stream_id, event.event_type, event.actor_id, payload, event.event_id),
                    EventAppend(receipt.stream_id, receipt.event_type, receipt.actor_id,
                                dict(receipt.payload) | {"target_payload_digest": content_digest(payload)}),
                ], expected_heads={event.stream_id: GENESIS_HASH, receipt.stream_id: GENESIS_HASH})
                with self.assertRaises(CapabilityAdmissionError):
                    self.registry.pin(self.session, self.manifest)

    def test_hash_chain_tamper_is_rejected_without_leaking_private_error_data(self):
        self.provision()
        self.store._connection.execute(
            "UPDATE ledger_events SET payload_json = ? WHERE event_type = ?",
            ('{"raw":"PRIVATE_CREDENTIAL_LABEL"}', "capability.reviewed"),
        )
        with self.assertRaises(CapabilityAdmissionError) as failure:
            self.snapshot()
        self.assertNotIn("PRIVATE_CREDENTIAL_LABEL", str(failure.exception))

    def test_missing_or_duplicated_operation_receipt_invalidates_grant(self):
        self.provision()
        stream = self.registry.request_stream_id("review:one")
        event = self.store.verify_stream(stream)[0]
        self.store.append_batch([
            EventAppend(stream, event.event_type, event.actor_id, event.payload),
        ], expected_heads={stream: event.event_hash})
        with self.assertRaises(CapabilityAdmissionError):
            self.snapshot()
        self.store._connection.execute("DELETE FROM ledger_events WHERE stream_id = ?", (stream,))
        with self.assertRaises(CapabilityAdmissionError):
            self.snapshot()

    def test_unexpected_trust_event_or_second_initial_pin_is_rejected(self):
        self.provision()
        pin_stream = self.registry.pin_stream_id(self.session, self.manifest.plugin_id)
        pin_event = self.store.verify_stream(pin_stream)[0]
        self.store.append_batch([
            EventAppend(pin_stream, "capability.pinned", self.owner, pin_event.payload),
        ], expected_heads={pin_stream: pin_event.event_hash})
        with self.assertRaises(CapabilityAdmissionError):
            self.snapshot()
        self.store._connection.execute(
            "DELETE FROM ledger_events WHERE stream_id = ? AND sequence = 2", (pin_stream,),
        )
        event = self.trust_events()[-1]
        self.store.append_batch([
            EventAppend(event.stream_id, "capability.unknown", self.owner, {}),
        ], expected_heads={event.stream_id: event.event_hash})
        with self.assertRaises(CapabilityAdmissionError):
            self.snapshot()

    def test_history_bounds_fail_closed_and_do_not_consume_request_ids(self):
        self.provision()
        with patch("aetheros.capabilities.durable.MAX_HISTORY_EVENTS", 1):
            with self.assertRaises(CapabilityAdmissionError):
                self.registry.review(self.manifest, approval=self.approval("too-many"))
        self.assertEqual(self.count(), 3)
        self.assertEqual(self.store.verify_stream(self.registry.request_stream_id("too-many")), ())
        with patch("aetheros.capabilities.durable.MAX_READ_EVENTS", 2):
            with self.assertRaises(CapabilityAdmissionError):
                self.snapshot()

    def test_legacy_registry_keeps_unbound_manifest_only_migration_contract(self):
        legacy = CapabilityRegistry()
        legacy.review(self.manifest, approval=self.approval("review"))
        pin = legacy.pin(self.session, self.manifest)
        snapshot = legacy.admission_snapshot(self.session, self.manifest.plugin_id, owner_id="unbound")
        self.assertFalse(legacy.durable)
        self.assertEqual(snapshot.pin, pin)
        self.assertIsNone(snapshot.binding_digest)
        self.assertIsNone(snapshot.owner_id)
        self.assertEqual(snapshot.expected_heads, {})
        legacy.migrate_pin(self.session, self.manifest, approval=self.approval("legacy-migrate"))


if __name__ == "__main__":
    unittest.main()
