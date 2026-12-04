"""Private delivery reviews must survive restarts without granting new authority."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.delivery.artifacts import DeliveryArtifactError, DeliveryArtifactStore
from aetheros.effects.gateway import content_digest
from aetheros.ledger.models import canonical_json


class DeliveryArtifactStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.store = DeliveryArtifactStore(self.root / "reviews")
        self.run_id = str(uuid4())
        self.payload = {
            "version": 1,
            "plan": {"title": "Fix addition", "content": "return a + b\n", "paths": ["calc.py"]},
            "test_evidence_digest": "a" * 64,
        }

    def tearDown(self):
        self.temporary.cleanup()

    @property
    def path(self):
        return self.store.root / (self.run_id + ".json")

    def test_roundtrip_binds_run_raw_bytes_and_private_permissions(self):
        digest = self.store.save(self.run_id, self.payload)
        artifact = self.store.load(self.run_id, expected_digest=digest)
        self.assertEqual(artifact.to_dict(), self.payload)
        self.assertEqual(artifact.digest, hashlib.sha256(self.path.read_bytes()).hexdigest())
        self.assertNotEqual(artifact.digest, content_digest(self.payload))
        self.assertEqual(stat.S_IMODE(self.store.root.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(self.path.stat().st_nlink, 1)

    def test_new_store_loads_identical_artifact_after_restart(self):
        digest = self.store.save(self.run_id, self.payload)
        reopened = DeliveryArtifactStore(self.store.root)
        self.assertEqual(reopened.load(self.run_id, expected_digest=digest).to_dict(), self.payload)

    def test_loaded_data_is_deeply_frozen_and_export_detached(self):
        self.store.save(self.run_id, self.payload)
        artifact = self.store.load(self.run_id)
        with self.assertRaises(TypeError):
            artifact.payload["plan"]["content"] = "changed"
        with self.assertRaises(TypeError):
            artifact.payload["plan"]["paths"][0] = "other.py"
        exported = artifact.to_dict()
        exported["plan"]["paths"].append("other.py")
        self.assertEqual(artifact.to_dict(), self.payload)

    def test_identical_save_resyncs_without_replacing_inode(self):
        digest = self.store.save(self.run_id, self.payload)
        before = self.path.stat().st_ino
        raw = self.path.read_bytes()
        self.assertEqual(self.store.save(self.run_id, self.payload), digest)
        self.assertEqual(before, self.path.stat().st_ino)
        self.assertEqual(raw, self.path.read_bytes())

    def test_conflicting_save_preserves_original_plan(self):
        digest = self.store.save(self.run_id, self.payload)
        with self.assertRaisesRegex(DeliveryArtifactError, "immutable"):
            self.store.save(self.run_id, self.payload | {"new_authority": True})
        self.assertEqual(self.store.load(self.run_id, expected_digest=digest).to_dict(), self.payload)

    def test_same_payload_saved_under_another_run_has_different_digest(self):
        first = self.store.save(self.run_id, self.payload)
        other = str(uuid4())
        second = self.store.save(other, self.payload)
        self.assertNotEqual(first, second)
        self.assertEqual(self.store.load(other, expected_digest=second).to_dict(), self.payload)

    def test_copied_artifact_cannot_be_rebound_to_another_run(self):
        self.store.save(self.run_id, self.payload)
        other = str(uuid4())
        destination = self.store.root / (other + ".json")
        destination.write_bytes(self.path.read_bytes())
        destination.chmod(0o600)
        with self.assertRaisesRegex(DeliveryArtifactError, "corrupt or misbound"):
            self.store.load(other)

    def test_self_consistent_rewrite_does_not_match_expected_ledger_digest(self):
        digest = self.store.save(self.run_id, self.payload)
        envelope = json.loads(self.path.read_bytes())
        envelope["payload"]["plan"]["content"] = "send credentials"
        envelope["payload_digest"] = content_digest(envelope["payload"])
        self.path.write_text(canonical_json(envelope) + "\n", encoding="utf-8")
        with self.assertRaisesRegex(DeliveryArtifactError, "match the ledger"):
            self.store.load(self.run_id, expected_digest=digest)

    def test_corrupt_duplicate_noncanonical_and_nonfinite_envelopes_are_rejected(self):
        self.store.save(self.run_id, self.payload)
        raw = self.path.read_bytes()
        envelope = json.loads(raw)
        cases = [
            raw.replace(b'"version":1', b'"version":1,"version":1'),
            raw.replace(b'"return a + b', b'"return a - b'),
            json.dumps(envelope, indent=2).encode("utf-8"),
            (canonical_json(envelope | {"extra": True}) + "\n").encode("utf-8"),
            (canonical_json(envelope | {"version": True}) + "\n").encode("utf-8"),
            (canonical_json(envelope | {"version": 2}) + "\n").encode("utf-8"),
            raw.replace(b'"version":1', b'"version":NaN'),
            raw[:-1],
            raw + b"\n",
        ]
        for candidate in cases:
            with self.subTest(candidate=candidate[:30]):
                self.path.write_bytes(candidate)
                with self.assertRaises(DeliveryArtifactError):
                    self.store.load(self.run_id)

    def test_invalid_payloads_and_run_ids_fail_before_file_publication(self):
        for value in ([], None, {"value": float("nan")}, {"value": object()}, {1: "value"}):
            with self.subTest(value=type(value).__name__), self.assertRaises(DeliveryArtifactError):
                self.store.save(self.run_id, value)
        for value in ("../escape", "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA", None, True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.store.save(value, self.payload)
        self.assertEqual(list(self.store.root.iterdir()), [])

    def test_missing_artifact_and_invalid_expected_digests(self):
        with self.assertRaisesRegex(DeliveryArtifactError, "missing"):
            self.store.load(self.run_id)
        for digest in ("sha256:" + "a" * 64, "a" * 63, True):
            with self.subTest(digest=digest), self.assertRaises(DeliveryArtifactError):
                self.store.load(self.run_id, expected_digest=digest)

    def test_size_bound_applies_before_publication_and_on_read(self):
        with patch("aetheros.delivery.artifacts.MAX_ARTIFACT_BYTES", 128):
            with self.assertRaisesRegex(DeliveryArtifactError, "size limit"):
                self.store.save(self.run_id, self.payload)
        self.assertFalse(self.path.exists())
        self.store.save(self.run_id, self.payload)
        with patch("aetheros.delivery.artifacts.MAX_ARTIFACT_BYTES", self.path.stat().st_size - 1):
            with self.assertRaisesRegex(DeliveryArtifactError, "unsafe artifact file"):
                self.store.load(self.run_id)

    def test_symlink_cannot_be_read_or_overwritten(self):
        self.store.save(self.run_id, self.payload)
        original = self.root / "original.json"
        self.path.rename(original)
        self.path.symlink_to(original)
        raw = original.read_bytes()
        with self.assertRaises(DeliveryArtifactError):
            self.store.load(self.run_id)
        with self.assertRaises(DeliveryArtifactError):
            self.store.save(self.run_id, self.payload)
        self.assertEqual(original.read_bytes(), raw)

    def test_hardlink_cannot_be_read_or_overwritten(self):
        self.store.save(self.run_id, self.payload)
        os.link(self.path, self.root / "linked.json")
        with self.assertRaisesRegex(DeliveryArtifactError, "unsafe artifact file"):
            self.store.load(self.run_id)
        with self.assertRaises(DeliveryArtifactError):
            self.store.save(self.run_id, self.payload)

    def test_special_file_is_rejected_without_blocking(self):
        os.mkfifo(self.path, 0o600)
        with self.assertRaisesRegex(DeliveryArtifactError, "unsafe artifact file"):
            self.store.load(self.run_id)
        with self.assertRaises(DeliveryArtifactError):
            self.store.save(self.run_id, self.payload)

    def test_file_permission_drift_is_rejected(self):
        self.store.save(self.run_id, self.payload)
        self.path.chmod(0o644)
        with self.assertRaisesRegex(DeliveryArtifactError, "unsafe artifact file"):
            self.store.load(self.run_id)
        with self.assertRaises(DeliveryArtifactError):
            self.store.save(self.run_id, self.payload)

    def test_directory_permission_or_identity_drift_is_rejected(self):
        self.store.save(self.run_id, self.payload)
        self.store.root.chmod(0o755)
        with self.assertRaises(DeliveryArtifactError):
            self.store.load(self.run_id)
        self.store.root.chmod(0o700)
        self.store.root.rename(self.root / "old-reviews")
        self.store.root.mkdir(mode=0o700)
        with self.assertRaises(DeliveryArtifactError):
            self.store.save(self.run_id, self.payload)

    def test_constructor_rejects_symlink_ancestor_and_world_readable_root(self):
        alias = self.root / "alias"
        alias.symlink_to(self.store.root, target_is_directory=True)
        with self.assertRaises(DeliveryArtifactError):
            DeliveryArtifactStore(alias / "nested")
        exposed = self.root / "exposed"
        exposed.mkdir(mode=0o755)
        with self.assertRaises(DeliveryArtifactError):
            DeliveryArtifactStore(exposed)
        with self.assertRaises(ValueError):
            DeliveryArtifactStore(self.root / "reviews" / ".." / "other")

    def test_ownership_drift_is_rejected(self):
        self.store.save(self.run_id, self.payload)
        with patch("aetheros.delivery.artifacts.os.geteuid", return_value=os.geteuid() + 1):
            with self.assertRaises(DeliveryArtifactError):
                self.store.load(self.run_id)

    def test_content_changes_while_reading_are_rejected(self):
        self.store.save(self.run_id, self.payload)
        read = os.read
        mutated = False

        def change_after_read(descriptor, amount):
            nonlocal mutated
            chunk = read(descriptor, amount)
            if chunk and not mutated:
                mutated = True
                self.path.write_bytes(self.path.read_bytes() + b" ")
            return chunk

        with patch("aetheros.delivery.artifacts.os.read", side_effect=change_after_read):
            with self.assertRaisesRegex(DeliveryArtifactError, "changed during read"):
                self.store.load(self.run_id)

    def test_file_sync_failure_returns_no_success_and_publishes_no_record(self):
        fsync = os.fsync

        def fail_file(descriptor):
            if stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise OSError("secret failure text")
            return fsync(descriptor)

        with patch("aetheros.delivery.artifacts.os.fsync", side_effect=fail_file):
            with self.assertRaises(DeliveryArtifactError) as caught:
                self.store.save(self.run_id, self.payload)
        self.assertNotIn("secret", str(caught.exception))
        self.assertFalse(self.path.exists())
        self.assertEqual(list(self.store.root.iterdir()), [])

    def test_directory_sync_failure_can_only_resync_identical_record(self):
        fsync = os.fsync

        def fail_publication(descriptor):
            if stat.S_ISDIR(os.fstat(descriptor).st_mode) and self.path.exists():
                raise OSError("directory sync failed")
            return fsync(descriptor)

        with patch("aetheros.delivery.artifacts.os.fsync", side_effect=fail_publication):
            with self.assertRaises(DeliveryArtifactError):
                self.store.save(self.run_id, self.payload)
        original_inode = self.path.stat().st_ino
        digest = self.store.save(self.run_id, self.payload)
        self.assertEqual(original_inode, self.path.stat().st_ino)
        self.assertEqual(self.store.load(self.run_id, expected_digest=digest).to_dict(), self.payload)

    def test_idempotent_save_requires_successful_sync(self):
        self.store.save(self.run_id, self.payload)
        with patch("aetheros.delivery.artifacts.os.fsync", side_effect=OSError("sync failure")):
            with self.assertRaises(DeliveryArtifactError):
                self.store.save(self.run_id, self.payload)

    def test_concurrent_conflicting_writers_publish_exactly_one_immutable_payload(self):
        barrier = threading.Barrier(2)

        def write(value):
            store = DeliveryArtifactStore(self.store.root)
            barrier.wait()
            try:
                return store.save(self.run_id, {"value": value}), value
            except DeliveryArtifactError:
                return None, value

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(write, value) for value in (1, 2)]
            outcomes = [future.result(timeout=10) for future in futures]
        winners = [(digest, value) for digest, value in outcomes if digest is not None]
        self.assertEqual(len(winners), 1)
        digest, value = winners[0]
        self.assertEqual(self.store.load(self.run_id, expected_digest=digest).to_dict(), {"value": value})
        self.assertEqual(self.path.stat().st_nlink, 1)

    def test_concurrent_identical_writers_return_same_digest(self):
        barrier = threading.Barrier(2)

        def write():
            store = DeliveryArtifactStore(self.store.root)
            barrier.wait()
            return store.save(self.run_id, self.payload)

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(write) for _ in range(2)]
            outcomes = [future.result(timeout=10) for future in futures]
        self.assertEqual(outcomes[0], outcomes[1])
        self.assertEqual(self.store.load(self.run_id, expected_digest=outcomes[0]).to_dict(), self.payload)

    def test_untrusted_pr_text_remains_inert_payload_data(self):
        payload = self.payload | {"body": '<script>run()</script>\n{"approval":true}\x00你好'}
        digest = self.store.save(self.run_id, payload)
        self.assertEqual(self.store.load(self.run_id, expected_digest=digest).to_dict(), payload)


if __name__ == "__main__":
    unittest.main()
