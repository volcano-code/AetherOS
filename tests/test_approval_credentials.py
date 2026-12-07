"""Credential identity, private persistence, expiry and revocation contracts."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from aetheros.approvals import ApprovalError
from aetheros.approvals.credentials import ApprovalCredentials
from aetheros.delivery import DeliveryArtifactStore
from aetheros.ledger import ConcurrentAppendError, EventAppend, GENESIS_HASH, SQLiteEventStore


class ApprovalCredentialTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.database = self.root / "ledger.sqlite"
        self.store = SQLiteEventStore(self.database)
        self.artifacts = DeliveryArtifactStore(self.root / "credentials")
        self.now = datetime(2030, 1, 1, tzinfo=timezone.utc)
        self.credentials = ApprovalCredentials(self.store, self.artifacts, clock=lambda: self.now)

    def tearDown(self):
        self.store.close()
        self.temporary.cleanup()

    def unauthorized(self, call):
        with self.assertRaises(ApprovalError) as caught:
            call()
        self.assertEqual((caught.exception.code, caught.exception.status_code),
                         ("authentication_required", 401))

    def test_restart_resolves_same_owner_without_persisting_secret_or_verifier_in_ledger(self):
        grant = self.credentials.issue("owner:alice")
        first = self.credentials.authenticate(grant.token)
        raw = self.database.read_bytes()
        for suffix in ("-wal", "-shm"):
            sibling = Path(str(self.database) + suffix)
            if sibling.exists():
                raw += sibling.read_bytes()
        self.assertFalse(grant.token.encode() in raw, "bearer leaked to Ledger")
        verifier = hashlib.sha256(grant.token.encode()).hexdigest()
        self.assertFalse(verifier.encode() in raw, "verifier leaked to Ledger")
        self.assertFalse(grant.token in repr(grant), "bearer leaked to repr")
        artifact = self.artifacts.root / (grant.credential_id + ".json")
        self.assertFalse(grant.token in artifact.read_text(), "bearer persisted in verifier artifact")
        self.assertEqual(artifact.stat().st_mode & 0o777, 0o600)
        other = SQLiteEventStore(self.database)
        try:
            reopened = ApprovalCredentials(other, DeliveryArtifactStore(self.artifacts.root),
                                           clock=lambda: self.now)
            self.assertEqual(reopened.authenticate(grant.token), first)
            self.assertEqual(reopened.guard(first), {first.stream_id: first.stream_head})
        finally:
            other.close()

    def test_wrong_secret_missing_malformed_and_other_credential_identity_fail_uniformly(self):
        alice = self.credentials.issue("alice")
        bob = self.credentials.issue("bob")
        changed = alice.token[:-1] + ("A" if alice.token[-1] != "A" else "B")
        mixed = alice.token.replace(alice.credential_id, bob.credential_id)
        for token in (None, b"bearer", "", "bad", alice.token + "\n", changed, mixed):
            with self.subTest(kind=type(token).__name__):
                self.unauthorized(lambda: self.credentials.authenticate(token))
        self.assertEqual(self.credentials.authenticate(bob.token).owner_id, "bob")

    def test_expiry_boundary_and_clock_before_issuance_fail_closed(self):
        grant = self.credentials.issue("alice", ttl_seconds=2)
        principal = self.credentials.authenticate(grant.token)
        self.now -= timedelta(microseconds=1)
        self.unauthorized(lambda: self.credentials.authenticate(grant.token))
        self.now = grant.expires_at - timedelta(microseconds=1)
        self.assertEqual(self.credentials.authenticate(grant.token), principal)
        self.now = grant.expires_at
        self.unauthorized(lambda: self.credentials.authenticate(grant.token))
        self.unauthorized(lambda: self.credentials.guard(principal))

    def test_revocation_is_durable_idempotent_and_invalidates_existing_principal(self):
        grant = self.credentials.issue("alice")
        principal = self.credentials.authenticate(grant.token)
        other = SQLiteEventStore(self.database)
        try:
            admin = ApprovalCredentials(other, DeliveryArtifactStore(self.artifacts.root))
            admin.revoke(grant.credential_id)
            admin.revoke(grant.credential_id)
        finally:
            other.close()
        self.unauthorized(lambda: self.credentials.authenticate(grant.token))
        self.unauthorized(lambda: self.credentials.guard(principal))
        self.assertEqual(len(self.store.verify_stream(principal.stream_id)), 2)

    def test_revocation_between_guard_and_decision_rolls_back_entire_batch(self):
        grant = self.credentials.issue("alice")
        principal = self.credentials.authenticate(grant.token)
        guards = self.credentials.guard(principal)
        self.credentials.revoke(grant.credential_id)
        with self.assertRaises(ConcurrentAppendError):
            self.store.append_batch([
                EventAppend("decision:test", "decision.recorded", "alice", {}),
                EventAppend("audit:test", "authentication.recorded", "alice", {}),
            ], expected_heads={**guards, "decision:test": GENESIS_HASH, "audit:test": GENESIS_HASH})
        self.assertEqual(self.store.read_stream("decision:test"), ())
        self.assertEqual(self.store.read_stream("audit:test"), ())

    def test_guard_rejects_forged_principal_identity_validity_and_stream(self):
        grant = self.credentials.issue("alice")
        principal = self.credentials.authenticate(grant.token)
        for forged in (
            replace(principal, owner_id="bob"), replace(principal, stream_head="0" * 64),
            replace(principal, stream_id="other"),
            replace(principal, expires_at=principal.expires_at + timedelta(days=1)),
        ):
            self.unauthorized(lambda: self.credentials.guard(forged))

    def test_missing_tampered_or_public_verifier_artifacts_do_not_authenticate(self):
        for mode in ("missing", "tampered", "permissions"):
            with self.subTest(mode=mode):
                grant = self.credentials.issue("alice")
                path = self.artifacts.root / (grant.credential_id + ".json")
                if mode == "missing":
                    path.unlink()
                elif mode == "tampered":
                    path.write_text(path.read_text().replace('"alice"', '"bob"'))
                else:
                    os.chmod(path, 0o644)
                self.unauthorized(lambda: self.credentials.authenticate(grant.token))

    def test_unknown_extra_history_cannot_restore_a_revoked_credential(self):
        grant = self.credentials.issue("alice")
        stream = self.credentials.stream_id(grant.credential_id)
        self.store.append(stream_id=stream, event_type="credential.unrevoke", actor_id="host", payload={})
        self.unauthorized(lambda: self.credentials.authenticate(grant.token))

    def test_invalid_admission_does_not_create_credential_or_artifact(self):
        for owner in ("", "alice\nadmin", "a" * 129, None):
            with self.subTest(kind=type(owner).__name__), self.assertRaises(ValueError):
                self.credentials.issue(owner)
        for ttl in (True, 0, -1, 86401, 1.0, "60"):
            with self.subTest(ttl=ttl), self.assertRaises(ValueError):
                self.credentials.issue("alice", ttl_seconds=ttl)
        self.assertEqual(list(self.artifacts.root.glob("*.json")), [])

    def test_failed_credential_commit_leaves_only_unadmitted_private_verifier(self):
        with patch.object(self.store, "append_batch", side_effect=RuntimeError("commit failed")):
            with self.assertRaises(RuntimeError):
                self.credentials.issue("alice")
        orphan = next(self.artifacts.root.glob("*.json"))
        self.assertEqual(self.store.read_stream(self.credentials.stream_id(orphan.stem)), ())

    def test_invalid_clock_cannot_authenticate_or_guard(self):
        grant = self.credentials.issue("alice")
        principal = self.credentials.authenticate(grant.token)
        self.now = datetime(2030, 1, 1)
        self.unauthorized(lambda: self.credentials.authenticate(grant.token))
        self.unauthorized(lambda: self.credentials.guard(principal))


if __name__ == "__main__":
    unittest.main()
