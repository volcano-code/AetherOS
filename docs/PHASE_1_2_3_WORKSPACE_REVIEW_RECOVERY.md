# Phase 1.2.3 — durable workspace review artifacts

> Historical Phase 1.2.3 implementation note. Phase 1.2.4 supersedes the opt-in adapter and service-object restart evidence; see [transactional workspace workflow](PHASE_1_2_4_DURABLE_WORKSPACE_WORKFLOW.md) for the required review store, fresh-process reopening and legacy-artifact handling.

This increment adds a private artifact store and a recovery adapter for workspace reviews. It persists the exact action, task/Harness/worker/workspace identities, expiry, old revision digest, replacement, unified diff, and before/after digests outside the append-only Event Ledger. The artifact is bounded to 128 KiB, content-digested, atomically written, and stored with directory mode 0700 and file mode 0600.

The recovery adapter binds the artifact digest to a task event and restores the exact pending review after the service and SQLite connection are recreated. It also records and restores the exact approved/denied owner decision from an append-only task event. It validates the restored artifact against the prepared action and current task, worker, workspace and capability identities.

Security boundary:
- Raw source and replacement text remain out of the Event Ledger, but are present in the private artifact store.
- Artifacts are not encrypted by this implementation. The host must use encrypted storage and restrict directory access to the service account.
- SHA-256 detects accidental corruption/mismatch, not a malicious writer able to replace both artifact and digest.
- Restore is limited to WAITING_APPROVAL. RUNNING, DISPATCH_STARTED and UNKNOWN effects are not replayed; they require worker fencing and explicit reconciliation.
- The adapter is currently opt-in: call persist immediately after prepare, record_decision before execute, and restore after restart. This is not yet a transactional web approval service.
- Approval receipts remain trusted-host inputs, not authentication.

Run: python -m unittest tests.test_workspace_review_recovery -v
