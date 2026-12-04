# Phase 1.2.4 — transactional workspace review workflow

## Problem and scope

Phase 1.2.3 saved a proposal only when the caller separately invoked `persist()`.
Its recovery tests reopened SQLite and service objects while retaining a worker
correlation. That was not sufficient evidence for a host-process restart. A
recorded denial also did not constrain the normal `execute()` path.

This increment makes exact review persistence part of task preparation, enforces
the recorded owner decision on every execution, and supports a newly constructed
host/client after an actual process exit. Hermes remains the sole Agent Runtime;
these are host-prepared file-edit tasks through its narrow registry seam, with no
model/provider calls or enabled model-visible tools.

## Preparation and storage contract

`WorkspaceTaskService(..., review_store=artifacts)` requires a private
`WorkspaceReviewStore`. `prepare()` validates the task, Harness, current capability
pin, workspace and edit, then constructs the immutable action and preview.

1. Save the complete review and original WorkspaceSpec in a bounded private v2
   artifact. Sync file contents and the containing directory before acknowledging.
2. Recheck capability admission and action expiry.
3. Submit one `SQLiteEventStore.append_batch()` with the original task head and
   a GENESIS precondition on the new effect stream. The batch contains task state
   transitions, execution start, fresh effect intent, prepared-change evidence,
   exact artifact digest reference and WAITING_APPROVAL.

All events commit, or none do. Concurrent preparers can leave unused private
artifacts, but only one proposal becomes the task's review. The filesystem and
SQLite are not one distributed transaction: an interruption before the database
commit can leave an orphan artifact. It cannot authorize a worker or create a
WAITING_APPROVAL task missing the referenced durable file. Artifact cleanup is a
future explicit retention operation, not an automatic deletion during recovery.

The batch primitive checks every written stream and any extra read-only stream
heads after acquiring the SQLite write transaction. It constructs each stream's
hash chain in order and rolls back on errors and interrupts. It runs no external
handler inside the database transaction.

## Durable decisions and execution

`record_decision(proposal, receipt)` records one approved or denied owner choice.
The exact request ID, task, effect, action digest, owner and event actor must match.
A repeat of the same choice is idempotent; a different choice is rejected.

`execute()` performs the same checks even if no separate `record_decision()` call
was made. It checks the exact artifact, current capability admission, unchanged
workspace root identity, WAITING_APPROVAL task and fresh INTENT_RECORDED effect.
It validates and claims from one task snapshot, guarded by both task/effect heads.

- Approval: commit the decision (if absent) and RUNNING claim together, then use
  the existing gateway to issue and consume the one-shot permit before invocation.
- Denial: commit the decision (if absent), CANCELLED state and execution failure
  together; issue no permit and invoke no worker.

A crash after the RUNNING claim remains an in-flight recovery problem. This phase
does not resume it. Existing unknown-outcome handling and non-replay guarantees
continue to apply. An expired approval cannot claim RUNNING; an exact denial may
still cancel an expired pending proposal.

## Fresh-process reopening

A new process opens the ledger and artifact store, obtains its expected workspace
from independent host configuration, and supplies a fresh capability registry
whose exact manifest has been admitted under current host policy:

```python
recovery = WorkspaceReviewRecovery.reopen(
    tasks, artifacts, task_id,
    capabilities=current_host_capabilities,
    expected_workspace=WorkspaceSpec.from_dict(saved_host_workspace_descriptor),
    hermes_root=reviewed_hermes_checkout,
    python_executable=provisioned_worker_python,
)
review = recovery.restore(task_id)
# Present review.proposal.preview and review.approval to the trusted host.
# A final decision, if needed, comes from that host's approval boundary.
result = recovery.service.execute(review.proposal, final_owner_receipt)
```

Reopening loads proposal and digest from one byte read and verifies the ledger
reference. It preserves the original workspace root device/inode, allowlist,
worker correlation, action/expiry, tool/schema/capability identities and exact
preview. It does not recapture a replacement directory's identity.

The new `WorkspaceWorkerClient` accepts an explicit canonical correlation label
for this host recovery path. A label is not a permit, trust record, AIAgent
conversation ID or live process identity. Reopening may pin an already reviewed
manifest but never reviews or trusts a manifest based on artifact contents. Missing
or revoked admission fails. Restoration rechecks task/effect heads before returning;
execution revalidates again. Restoration itself never invokes a worker.

Recovery accepts WAITING_APPROVAL plus exactly one matching fresh effect intent.
PERMITTED, DISPATCH_STARTED, UNKNOWN, terminal effects, RUNNING tasks, wrong owners,
wrong request IDs, modified artifacts and changed workspace identities fail closed.

## Artifact hardening

- Private 0700 directories and 0600 files owned by the effective service user;
  permission drift is rejected, not silently repaired.
- No-follow directory traversal with pinned root device/inode; reads/writes
  reject a replaced root or symlink ancestor.
- Bounded, nonblocking reads of single-link regular files; reject FIFO, symlink,
  hardlink, special files, concurrent modification and oversized data.
- Directory-level cooperative flock, unique temporary files, complete writes,
  file fsync, rename publication and directory fsync. No hardlink publication;
  a crash cannot leave a permanently unreadable two-link published artifact.
- Strict canonical JSON with closed shapes, duplicate/non-finite value rejection,
  action/preview/workspace consistency checks and the exact ledger-bound digest.

These controls assume trusted same-permission processes and an isolated host
workspace. Artifacts remain plaintext. Encryption, keys, retention and backup
policy are not supplied by this implementation.

## Compatibility and migration

The required `review_store` keyword is an intentional internal API change before
release. All repository callers and probes supply it. The old recovery adapter's
`persist()` method is now an idempotent check of the already committed reference;
it does not independently publish a second reference or reconstruct missing facts.

The store can inspect legacy v1 artifacts, but they contain no original workspace
descriptor. Native recovery refuses them. Do not automatically add a newly captured
workspace identity or convert an old approval. A trusted host must inspect the old
task and explicitly cancel/reprepare under a fresh review if migration is required.

## Evidence and quality gates

The deterministic suite includes:

- multi-stream transaction rollback and competing SQLite connections;
- automatic artifact preparation and failure-before-commit behavior;
- immutable owner decisions, exact request binding and atomic execution claims;
- new client/capability instances, current-admission failures and root replacement;
- unsafe-effect recovery rejection and concurrent decision changes;
- store permissions, file types, strict schemas, concurrent saves, and real process
  exit immediately before/after artifact rename.

`scripts/aetheros_workspace_recovery_probe.py` additionally starts independent
producer and consumer Python host processes. A producer prepares and records a
host-fixture decision, exits, and a consumer reopens from disk with independently
supplied host workspace/capability configuration. The approved scenario invokes
the actual pinned Hermes registry worker and verifies one durable dispatch; the
denied scenario rejects a conflicting receipt and verifies zero dispatches. Both
verify unchanged review identity and reject terminal replay. The report exposes
process IDs and explicitly marks the host trust fixture and lack of live model use.

The Python 3.14 registry CI job runs this probe alongside the original registry
and workspace-worker probes. Python 3.12/3.13 run deterministic contracts; package
build/install and compliance jobs remain active.

Phase 1.2.3's final CI command had ignored Ruff E701/E702. This increment removes
both exceptions and fixes the source/test formatting so the original
`ruff check --select E4,E7,E9,F aetheros tests scripts` gate passes unchanged.

## Remaining boundaries

> Follow-up: [Phase 1.2.5](PHASE_1_2_5_WORKER_OWNERSHIP.md) now supplies scoped worker leases, write-boundary fencing and operational recovery. Pending-review reopening remains a separate API and does not resume an in-flight effect.

Worker leases, heartbeats, fencing and in-flight reconciliation are the next
ownership/recovery increment. Isolated test execution and the product's governed
GitHub delivery connector follow separately. This development PR being pushed to
GitHub is not evidence that AetherOS itself has an Issue-to-PR connector. Full
Hermes runtime dispatch coverage, authenticated approval service, durable capability
admission and real Agent-generated proposals still have their existing gates.
