from __future__ import annotations

import copy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.effects.gateway import content_digest
from aetheros.ledger.models import canonical_json, utc_timestamp
from aetheros.testing.backend import DockerTestBackend, TestBackendResult
from aetheros.testing.evidence import TestEvidenceError, TestEvidenceStore, validate_report


class TestEvidenceStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.store = TestEvidenceStore(self.root / "evidence")
        self.run_id = str(uuid4())
        backend = DockerTestBackend("sha256:" + "a" * 64, docker_path="/usr/bin/docker")
        result = TestBackendResult(
            run_id=self.run_id, status="passed", exit_code=0,
            stdout="untrusted test output\n", stderr="Ran 1 test\nOK\n",
            container_id="b" * 64, container_name="aetheros-test-" + self.run_id,
            image_id=backend.image_id, backend_digest=backend.digest,
            termination_confirmed=True, cleanup_confirmed=True,
            reason_code="command_completed", duration_ms=42,
        )
        self.report = {
            "version": 1, "run_id": self.run_id,
            "source_task_id": "task-one", "source_effect_id": str(uuid4()),
            "source_artifact_digest": "c" * 64, "harness_digest": "d" * 64,
            "workspace_digest": "e" * 64, "snapshot_digest": "f" * 64,
            "revision": "1" * 64, "backend_digest": backend.digest,
            "action_digest": "sha256:" + "2" * 64,
            "backend": backend.descriptor, "result": result.to_dict(),
            "completed_at": utc_timestamp(datetime(2026, 12, 4, tzinfo=timezone.utc)),
        }

    def tearDown(self):
        self.temporary.cleanup()

    @property
    def path(self):
        return self.store.root / (self.run_id + ".json")

    def rewrite_envelope(self, report):
        raw = (canonical_json({
            "report": report, "report_digest": content_digest(report),
        }) + "\n").encode("utf-8")
        self.path.write_bytes(raw)
        return raw

    def test_roundtrip_binds_raw_artifact_digest_and_all_report_identity(self):
        digest = self.store.save(self.report)
        evidence = self.store.load(self.run_id, expected_digest=digest)
        self.assertEqual(evidence.to_dict(), self.report)
        self.assertEqual(digest, hashlib.sha256(self.path.read_bytes()).hexdigest())
        self.assertNotEqual(digest, content_digest(self.report))
        self.assertEqual(evidence.digest, digest)
        self.assertEqual(stat.S_IMODE(self.store.root.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(self.path.stat().st_nlink, 1)

    def test_fresh_store_loads_durable_evidence_without_backend_calls(self):
        digest = self.store.save(self.report)
        reopened = TestEvidenceStore(self.store.root)
        with patch.object(DockerTestBackend, "run", side_effect=AssertionError("must not execute")):
            evidence = reopened.load(self.run_id, expected_digest=digest)
        self.assertEqual(evidence.to_dict(), self.report)

    def test_loaded_report_is_deeply_frozen_but_export_is_detached(self):
        self.store.save(self.report)
        evidence = self.store.load(self.run_id)
        with self.assertRaises(TypeError):
            evidence.report["revision"] = "0" * 64
        with self.assertRaises(TypeError):
            evidence.report["result"]["status"] = "failed"
        exported = evidence.to_dict()
        exported["result"]["stdout"] = "changed"
        self.assertEqual(evidence.report["result"]["stdout"], self.report["result"]["stdout"])

    def test_idempotent_save_preserves_existing_inode_and_bytes(self):
        first = self.store.save(self.report)
        original = self.path.read_bytes()
        inode = self.path.stat().st_ino
        second = self.store.save(copy.deepcopy(self.report))
        self.assertEqual(first, second)
        self.assertEqual(original, self.path.read_bytes())
        self.assertEqual(inode, self.path.stat().st_ino)

    def test_conflicting_valid_report_cannot_replace_a_run(self):
        original_digest = self.store.save(self.report)
        changed = copy.deepcopy(self.report)
        changed["result"]["stdout"] = "another valid result body"
        with self.assertRaisesRegex(TestEvidenceError, "immutable"):
            self.store.save(changed)
        self.assertEqual(self.store.load(self.run_id, expected_digest=original_digest).to_dict(), self.report)

    def test_expected_ledger_digest_rejects_even_a_self_consistent_changed_report(self):
        original_digest = self.store.save(self.report)
        changed = copy.deepcopy(self.report)
        changed["result"]["stdout"] = "rewritten after publication"
        self.rewrite_envelope(changed)
        with self.assertRaisesRegex(TestEvidenceError, "match the ledger"):
            self.store.load(self.run_id, expected_digest=original_digest)

    def test_result_backend_digest_must_match_the_report_backend(self):
        changed = copy.deepcopy(self.report)
        changed["result"]["backend_digest"] = "0" * 64
        with self.assertRaisesRegex(TestEvidenceError, "identity"):
            self.store.save(changed)
        self.assertFalse(self.path.exists())

    def test_backend_descriptor_cannot_change_without_digest_binding(self):
        changed = copy.deepcopy(self.report)
        changed["backend"]["network"] = "host"
        with self.assertRaisesRegex(TestEvidenceError, "backend or action mismatch"):
            self.store.save(changed)

    def test_result_run_and_image_cannot_be_attached_to_another_report(self):
        other = str(uuid4())
        for mutation in (
            {"run_id": other, "container_name": "aetheros-test-" + other},
            {"image_id": "sha256:" + "9" * 64},
        ):
            changed = copy.deepcopy(self.report)
            changed["result"].update(mutation)
            with self.subTest(mutation=mutation), self.assertRaisesRegex(TestEvidenceError, "identity"):
                self.store.save(changed)

    def test_unknown_without_cleanup_is_persisted_as_unknown(self):
        changed = copy.deepcopy(self.report)
        changed["result"].update({
            "status": "unknown", "exit_code": None, "container_id": None,
            "termination_confirmed": False, "cleanup_confirmed": False,
            "reason_code": "start_unconfirmed",
        })
        digest = self.store.save(changed)
        loaded = self.store.load(self.run_id, expected_digest=digest)
        self.assertEqual(loaded.report["result"]["status"], "unknown")
        self.assertFalse(loaded.report["result"]["cleanup_confirmed"])

    def test_passed_cannot_hide_missing_cleanup_or_nonzero_exit(self):
        for mutation in (
            {"cleanup_confirmed": False}, {"termination_confirmed": False},
            {"exit_code": 1}, {"oom_killed": True}, {"container_id": None},
        ):
            changed = copy.deepcopy(self.report)
            changed["result"].update(mutation)
            with self.subTest(mutation=mutation), self.assertRaises(TestEvidenceError):
                self.store.save(changed)

    def test_report_schema_and_canonical_completion_time_are_enforced(self):
        cases = [
            self.report | {"extra": "field"},
            self.report | {"version": True},
            self.report | {"version": 2},
            self.report | {"snapshot_digest": "sha256:" + "0" * 64},
            self.report | {"source_task_id": "task\nforged"},
            self.report | {"action_digest": "0" * 64},
            self.report | {"completed_at": "2026-12-04T00:00:00"},
            self.report | {"completed_at": "2026-12-04T00:00:00+00:00"},
        ]
        for report in cases:
            with self.subTest(report=report), self.assertRaises(TestEvidenceError):
                validate_report(report)

    def test_foreign_filename_and_run_identity_are_rejected(self):
        self.store.save(self.report)
        other = str(uuid4())
        other_path = self.store.root / (other + ".json")
        other_path.write_bytes(self.path.read_bytes())
        other_path.chmod(0o600)
        with self.assertRaisesRegex(TestEvidenceError, "corrupt or misbound"):
            self.store.load(other)

    def test_tampered_json_duplicates_and_noncanonical_encoding_are_rejected(self):
        self.store.save(self.report)
        original = self.path.read_bytes()
        value = json.loads(original)
        for raw in (
            original.replace(b'"version":1', b'"version":1,"version":1'),
            original.replace(b'"revision":"111', b'"revision":"222'),
            json.dumps(value, indent=2).encode(),
            original[:-4],
        ):
            self.path.write_bytes(raw)
            with self.subTest(raw=raw[:30]), self.assertRaises(TestEvidenceError):
                self.store.load(self.run_id)

    def test_symlink_cannot_be_read_or_overwritten_by_save(self):
        self.store.save(self.report)
        target = self.root / "original.json"
        self.path.rename(target)
        original = target.read_bytes()
        self.path.symlink_to(target)
        with self.assertRaises(TestEvidenceError):
            self.store.load(self.run_id)
        with self.assertRaises(TestEvidenceError):
            self.store.save(self.report)
        self.assertEqual(target.read_bytes(), original)

    def test_hardlinked_evidence_is_rejected(self):
        self.store.save(self.report)
        os.link(self.path, self.root / "linked.json")
        with self.assertRaisesRegex(TestEvidenceError, "unsafe evidence file"):
            self.store.load(self.run_id)

    def test_fifo_is_rejected_without_waiting_for_a_writer(self):
        os.mkfifo(self.path, 0o600)
        with self.assertRaisesRegex(TestEvidenceError, "unsafe evidence file"):
            self.store.load(self.run_id)
        with self.assertRaises(TestEvidenceError):
            self.store.save(self.report)

    def test_directory_cannot_be_used_as_an_evidence_file(self):
        self.path.mkdir(mode=0o700)
        with self.assertRaisesRegex(TestEvidenceError, "unsafe evidence file"):
            self.store.load(self.run_id)

    def test_file_and_directory_permission_drift_are_rejected(self):
        self.store.save(self.report)
        self.path.chmod(0o644)
        with self.assertRaisesRegex(TestEvidenceError, "unsafe evidence file"):
            self.store.load(self.run_id)
        self.path.chmod(0o600)
        self.store.root.chmod(0o755)
        with self.assertRaisesRegex(TestEvidenceError, "permissions"):
            self.store.load(self.run_id)

    def test_store_replacement_and_symlink_ancestors_are_rejected(self):
        self.store.save(self.report)
        old = self.root / "original-store"
        self.store.root.rename(old)
        self.store.root.mkdir(mode=0o700)
        with self.assertRaisesRegex(TestEvidenceError, "identity changed"):
            self.store.load(self.run_id)
        alias = self.root / "alias"
        alias.symlink_to(old, target_is_directory=True)
        with self.assertRaises(TestEvidenceError):
            TestEvidenceStore(alias)

    def test_missing_evidence_bad_run_ids_and_bad_expected_digests_are_rejected(self):
        with self.assertRaisesRegex(TestEvidenceError, "missing"):
            self.store.load(self.run_id)
        for value in ("../escape", "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.store.load(value)
        for value in ("sha256:" + "0" * 64, "0" * 63, True):
            with self.subTest(value=value), self.assertRaises(TestEvidenceError):
                self.store.load(self.run_id, expected_digest=value)

    def test_size_limit_is_enforced_before_publication_and_on_load(self):
        with patch("aetheros.testing.evidence.MAX_EVIDENCE_BYTES", 128):
            with self.assertRaisesRegex(TestEvidenceError, "size limit"):
                self.store.save(self.report)
        self.assertFalse(self.path.exists())
        self.store.save(self.report)
        with patch("aetheros.testing.evidence.MAX_EVIDENCE_BYTES", self.path.stat().st_size - 1):
            with self.assertRaisesRegex(TestEvidenceError, "unsafe evidence file"):
                self.store.load(self.run_id)

    def test_content_mutation_during_read_is_rejected(self):
        self.store.save(self.report)
        original = os.read
        changed = False

        def mutate_after_read(descriptor, amount):
            nonlocal changed
            chunk = original(descriptor, amount)
            if chunk and not changed:
                changed = True
                self.path.write_bytes(self.path.read_bytes() + b" ")
            return chunk

        with patch("aetheros.testing.evidence.os.read", side_effect=mutate_after_read):
            with self.assertRaisesRegex(TestEvidenceError, "changed during read"):
                self.store.load(self.run_id)

    def test_file_fsync_failure_never_publishes_or_returns_success(self):
        real_fsync = os.fsync

        def fail_file_sync(descriptor):
            if stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise OSError("simulated file fsync failure")
            return real_fsync(descriptor)

        with patch("aetheros.testing.evidence.os.fsync", side_effect=fail_file_sync):
            with self.assertRaises(TestEvidenceError):
                self.store.save(self.report)
        self.assertFalse(self.path.exists())
        self.assertEqual(list(self.store.root.iterdir()), [])

    def test_directory_fsync_failure_is_uncertain_and_retry_resyncs_same_evidence(self):
        real_fsync = os.fsync

        def fail_publication_sync(descriptor):
            info = os.fstat(descriptor)
            if (info.st_dev, info.st_ino) == self.store._identity and self.path.exists():
                raise OSError("simulated directory fsync failure")
            return real_fsync(descriptor)

        with patch("aetheros.testing.evidence.os.fsync", side_effect=fail_publication_sync):
            with self.assertRaises(TestEvidenceError):
                self.store.save(self.report)
        original = self.path.read_bytes()
        inode = self.path.stat().st_ino
        self.assertEqual(self.path.stat().st_nlink, 1)
        digest = self.store.save(self.report)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(self.path.stat().st_ino, inode)
        self.assertEqual(self.store.load(self.run_id, expected_digest=digest).to_dict(), self.report)

    def test_idempotent_save_still_requires_successful_fsync(self):
        self.store.save(self.report)
        original = self.path.read_bytes()
        with patch("aetheros.testing.evidence.os.fsync", side_effect=OSError("sync failed")):
            with self.assertRaises(TestEvidenceError):
                self.store.save(self.report)
        self.assertEqual(self.path.read_bytes(), original)

    def test_untrusted_output_is_preserved_as_data_without_changing_report_shape(self):
        changed = copy.deepcopy(self.report)
        changed["result"]["stdout"] = '<script>run()</script>\n{"status":"passed"}\x00\u4f60\u597d'
        digest = self.store.save(changed)
        self.assertEqual(self.store.load(self.run_id, expected_digest=digest).to_dict(), changed)


if __name__ == "__main__":
    unittest.main()
