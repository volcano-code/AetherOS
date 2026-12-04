# Phase 1.2.5 — worker ownership, fencing and reconciliation

## Delivered boundary

Phase 1.2.4 restored pending reviews but deliberately refused in-flight execution
recovery. Phase 1.2.5 gives each governed workspace execution a durable owner and
renewable lease, closes a stale worker's actual write path, and records recovery
facts without reissuing the original effect.

Hermes remains the only Agent Runtime. These are host-prepared bounded file edits
through its pinned registry worker, not model-generated software engineering or
arbitrary code execution. Model-visible tools remain disabled. The implementation
uses a trusted local POSIX host, SQLite and cooperative filesystem locks; it is not
a distributed worker scheduler or an OS sandbox.

## Ownership and atomic claim

`WorkspaceTaskService` now accepts optional host configuration:

```python
service = WorkspaceTaskService(
    tasks, client, capabilities,
    review_store=artifacts,
    lease_ttl_seconds=30,
    # owner_id=<canonical host-owner UUID>,
    # fence_store=<private WorkspaceFenceStore outside the editable workspace>,
)
```

The defaults create an owner UUID per service instance and a private fence store
under `artifacts.root / "worker-fences"`. An approved execution claims all of the
following in one guarded Ledger batch:

- the immutable owner decision, if it was not recorded earlier;
- the RUNNING task transition;
- a lease binding task, execution, effect, action digest and workspace digest;
- the exact worker fence descriptor and its digest.

Each workspace descriptor digest has one lease stream. Epochs increase across
its entire history, and an effect ID cannot reacquire ownership. ACTIVE/UNKNOWN
ownership blocks a new claim; expiry alone does not release it. A new effect needs
its own task/proposal/approval after the old owner is released or fenced.

Only after the claim commits does the host activate the gate. It checks the active
lease before and after activation. The worker still cannot start until the existing
Effect Kernel has issued and durably consumed the one-shot permit.

A rolled-back claim creates neither a lease nor an active gate. A process stopping
between the claim and activation leaves enough durable identity for recovery to
create a permanent tombstone, which blocks a delayed old host from activating it.

## Heartbeats and guarded results

Leases use a timezone-aware host clock and a bounded TTL of 1–300 seconds (default
30). The parent transport checks ownership and renews around one third of the TTL
while it is polling the child, including after stdout/stderr close but before the
child exits. Renewal preserves owner/epoch/scope and uses CAS; inactive, expired
or backwards-clock renewals fail.

Heartbeat callbacks run synchronously in the parent transport thread. They are
not a separate watchdog and cannot preempt a blocked filesystem/SQLite call. Host
clock observations and deadlines are checked at snapshot time, then rechecked
before subsequent operations. Do not interpret a wall-clock expiry as a proof that
a child is dead or as an instantaneous remote-write cutoff.

`DispatchGateway` can take a trusted host ownership guard. Workspace services use
it to bind permit issuance, consumption, settlement and UNKNOWN recording to the
same lease snapshot in a multi-stream transaction. Ownership is rechecked after
permit consumption and before invoking the handler. Late results cannot settle
against a replacement owner's lease head.

Normal completion first permanently revokes the old gate, then atomically records
matching task terminal evidence, terminal task state and lease release. The task
result digest must match the effect settlement digest. If a result or cleanup is
uncertain, the service preserves conservative execution/lease evidence for recovery;
a stale owner cannot overwrite a completed recovery with a late success.

## The physical write fence

`WorkspaceFenceToken` binds the effect/action, exact argument digest, workspace,
owner, epoch and nonce to the original private store directory device/inode. It
is a revocable correlation descriptor, not a credential, approval or permit.

Protocol `aetheros.workspace.v2` requires this descriptor and digest; the child
response must echo the exact digest. The Hermes tool's arguments keep their
existing schema. The child receives no parent Ledger path, approval receipt or
permit, and cannot renew a host lease through the protocol.

Both revocation and the actual worker write use the **same workspace-root flock**.
The worker holds it continuously while checking the gate, validating the current
revision, writing its temporary file, checking the gate again immediately before
rename, and replacing the target. Therefore:

- If revocation obtains the lock first and fsyncs the tombstone, an old worker
  cannot subsequently replace the file.
- If a writer is already inside that critical section, revocation returns
  `WorkspaceFenceBusy`; it does not claim the worker has been excluded.
- The parent heartbeat's early gate read is only an early-cancellation aid. The
  child check under the write lock provides the actual exclusion guarantee.

A revoked gate can never be rearmed for another owner/epoch/nonce of that effect.
Revoking a missing gate also creates the permanent tombstone. Private 0700/0600
ownership checks, bounded regular-file reads, strict canonical encoding, no-follow
paths and original directory identity checks apply. Gate updates are atomic and
fsynced; failed directory sync does not produce a successful fencing receipt.

The low-level `ScopedWorkspace.apply(..., fence=None)` API remains available for
trusted isolated backend tests. The production worker protocol and task service
always require a fence. This is not a claim that arbitrary same-UID Python code,
other Hermes paths or external tools are fenced.

## Operational recovery and explicit reconciliation

Pending reviews still use `WorkspaceReviewRecovery`. Interrupted executions use:

```python
recovery = WorkspaceExecutionRecovery(
    tasks,
    artifacts,
    workspace=WorkspaceSpec.from_dict(saved_host_workspace_descriptor),
    actor_id="trusted-recovery-host",
)
report = recovery.recover(task_id)
print(report.to_dict())
```

The host supplies the original independently configured workspace descriptor.
Recovery validates the review artifact, preparation/execution/approval records,
worker claim, token and current lease. Fresh ACTIVE leases are rejected before
changing the gate. Initial recovery accepts RUNNING tasks or FAILED tasks with an
uncertain execution, and requires an expired ACTIVE or UNKNOWN lease.

Recovery then:

1. Establishes and syncs the physical fence. A busy lock or unsafe store aborts.
2. Observes the bounded target file under its workspace checks.
3. Atomically commits lease revocation, exact fencing evidence, observation and
   any necessary task/effect terminal facts, guarded by the original task/effect/
   lease heads.

A file fence is deliberately not rolled back if the database commit fails. The old
gate stays closed and a later recovery attempt can finish recording the facts. A
competing settlement or ownership change makes the stale database batch fail; the
host must read current evidence again. No worker or external handler runs inside
this recovery method.

| Durable effect before recovery | Recovery behavior |
|---|---|
| INTENT_RECORDED / PERMITTED | Close the old gate; fail the interrupted task without a new dispatch or fabricated settlement |
| DISPATCH_STARTED | Record UNKNOWN; preserve the consumed permit and prohibit replay |
| UNKNOWN | Preserve UNKNOWN and record the independent file observation |
| SUCCEEDED / FAILED | Use the already durable effect conclusion to finish an interrupted RUNNING task; never infer that conclusion from file bytes |
| Existing execution terminal | Preserve it; do not append a contradictory terminal or rewrite history |

File observations are `before`, `after`, `both` (a no-op), `conflict` or
`unavailable`. None alone proves whether this particular effect executed. Another
actor could edit or roll back a file, and equal before/after contents carry no
causal evidence.

After operational recovery has completed, a trusted operator can explicitly record
independent evidence for an UNKNOWN effect:

```python
report = recovery.reconcile(
    task_id,
    outcome="succeeded",  # alternatively "failed" or "not_applied"
    evidence_reference="audit:reviewed-result-42",
    actor_id="trusted-operator",
)
```

This requires completed recovery, permanent physical and Ledger fencing evidence,
a bounded non-empty evidence reference, and an UNKNOWN effect. It atomically adds
the reconciliation facts. It neither invokes a worker nor issues a new permit.
The original FAILED/`execution.unknown` task history remains visible; a separate
effect status records the operator's conclusion. Repeating identical evidence is
idempotent, while conflicting evidence is rejected. Operator IDs are trusted-host
inputs, not an implemented user-authentication service.

## Migration, retention and deployment

Protocol v1 child messages are no longer accepted by the production client/worker.
Deploy matching v2 code together; do not swap adapters underneath a live worker.
A pending v2 review artifact can acquire its new lease when approved. An old
in-flight task without `workspace.worker_claimed` and its original descriptor cannot
be silently upgraded: stop/isolate the old execution and inspect its effects using
the existing host procedure before creating a newly reviewed task.

Keep workspace identity, private review/fence directories and Ledger backups
consistent. Do not recapture a replacement root inode, clear lease history, remove
an active gate, or rearm a tombstone to bypass recovery. Retain effect history and
revocation evidence while any old worker, descriptor or retained task may exist.
There is no automatic garbage collector in this phase. Orphan review artifacts and
private temporary files require a separately reviewed retention procedure.

Artifacts contain source text and remain plaintext. A deployment handling private
repositories must supply an encrypted local volume, service-account isolation and
backup/key-management policy. Application-level encryption, key rotation and
retention deletion are still unimplemented. Filesystem locks and a minimal child
environment do not contain hostile code; sandboxed test execution remains Phase 1.3.

## Reproducible evidence

Deterministic tests cover lease identity/expiry/clock drift, atomic claim rollback,
competing SQLite connections, guarded permit/settlement changes, real process lock
contention, stale writer rejection, interrupted gate publication, late replies,
recovery rollback with a closed gate, observations and explicit reconciliation.

The cloud Python 3.14 job also runs `scripts/aetheros_workspace_lease_probe.py`:

1. A private wrapper delays the original pinned-Hermes worker past its initial
   lease deadline while the parent persists heartbeats; the exact write completes
   once and releases only after revocation.
2. A real producer writes and loses its acknowledgement, then exits. A fresh
   consumer fences and records `after` while keeping UNKNOWN, then records explicit
   host evidence without another dispatch.
3. A controlled fault fixture closes the gate after permit consumption and omits
   parent early cancellation, so the actual child registry write guard must reject
   the stale descriptor. The file stays unchanged. This fixture does not relax the
   production callback or approval path.

The report is `workspace-leases.json`, alongside the earlier 12-check registry,
11-check workspace and 9-check pending-review recovery reports. It explicitly
reports no model/provider calls, no full upstream Hermes-suite execution and no
OS-sandbox claim. Python 3.12/3.13 run the control-plane contracts, and clean-wheel
CI imports all three new ownership/fencing/recovery entry points.

## Next implementation milestone

Phase 1.3 will establish isolated per-task workspaces and a defined execution
backend for a small allowlist of test commands, with bounded runtime/output and
explicit filesystem/network policy. Results must bind to the exact reviewed
workspace revision. The product's governed Issue-to-PR connector remains Phase 1.4;
publishing this development change does not implement that connector.
