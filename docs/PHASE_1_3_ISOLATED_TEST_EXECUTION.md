# Phase 1.3 — isolated tests of an exact reviewed revision

Phase 1.2.5 established ownership and fencing for reviewed workspace edits.
Phase 1.3 adds a separate, explicitly approved test attempt against a copied
snapshot of a completed edit. The existing Effect Kernel governs its one-shot
dispatch; Linux Docker provides the execution boundary. Hermes remains the sole
Agent runtime. The test backend executes a fixed command without a model loop.

## Delivered scope

- Capture an independent, content-verified snapshot of the source workspace's
  explicit file allowlist, including the test files the host chose to admit.
- Bind test approval to the source task/effect, source review artifact, Harness,
  snapshot, command profile, immutable runtime image and resource limits.
- Launch one restricted local container only after the test permit is consumed.
- Keep bounded stdout/stderr and container outcome in a private immutable report;
  publish only the report reference and result summary to the Ledger.
- Reopen pending test proposals and owner decisions in a new host process;
  read completed historical evidence without executing Docker again.
- Exercise the real edit-to-test path and containment/failure fixtures in a
  dedicated cloud CI job. Its artifacts report what actually ran.

This is a host-facing library workflow. It does not enable model-visible tools,
generate code proposals with an LLM, add an authenticated approval UI, or create
product-generated GitHub pull requests.

## Workflow and identities

1. The existing `WorkspaceTaskService` completes one approved file edit. The
   source task must be `COMPLETED`, and its exact effect must be durably
   `SUCCEEDED` with the corresponding result digest and review artifact.
2. `TestExecutionService.prepare()` captures a new snapshot. The edited file in
   that snapshot must still have the reviewed after-digest. Other admitted files,
   including tests, are captured as part of this new, separately reviewed input.
3. The service atomically records the test effect intent and `test.prepared`,
   guarding the original source task/effect heads. The proposal binds the full
   snapshot descriptor, fixed backend descriptor, source review and Harness.
4. The owner independently approves or denies that exact test action. Approval
   of a source edit is not approval to execute its code. Changing the snapshot,
   runtime image, command or limits changes the test action.
5. Approval and `test.claimed` are committed with compare-and-swap guards. The
   Effect Kernel issues and consumes a one-shot permit before invoking Docker.
6. The snapshot is verified before and after execution. The private report is
   validated, published and synced before effect settlement and the terminal
   test event reference it.
7. `read_result()` returns the historical result and, when available, its
   verified report. It does not execute tests or certify a later source tree.

Each attempt has a canonical UUID `run_id`, which is also its effect ID and
execution correlation ID. Its event stream is `test-run:<run_id>`; the source
edit remains a separate completed task. Test failure does not rewrite a
successful edit into a failed edit. A new attempt is a new explicit preparation
and approval, never a replay of an old run.

The `revision` is a SHA-256 digest of the sorted file-content manifest, not a Git
commit SHA or a digest of the complete repository. The separate `snapshot.digest`
also binds the run, source workspace descriptor and copied directory identity.
The backend digest binds its image ID, fixed command and resource policy.

## Snapshot API and filesystem boundary

```python
from aetheros.testing.snapshot import SnapshotStore, WorkspaceSnapshot

snapshots = SnapshotStore(private_snapshot_directory)
revision = snapshots.revision_for(workspace)
snapshot = snapshots.capture(
    workspace,
    run_id=canonical_run_uuid,
    expected_revision=revision,  # Optional optimistic source revision check.
)
snapshots.validate(snapshot)
restored_snapshot = snapshots.load(snapshot.run_id)

descriptor = snapshot.to_dict()
same_descriptor = WorkspaceSnapshot.from_dict(descriptor)
```

`workspace` is the original host-owned `WorkspaceSpec`, with its pinned root
device/inode and explicit `allowed_paths`. `WorkspaceSnapshot` contains
`run_id`, `workspace_digest`, `revision`, `files`, `root`, `root_device` and
`root_inode`. Each `SnapshotFile` contains `path`, `size` and `sha256`.

Capture uses the source root's cooperative shared lock, no-follow directory/file
opens, stable file metadata and root identity checks. It rejects traversal,
symbolic links, hard links and special files. It does not recursively copy the
repository or automatically discover configuration, dependencies or secrets.

| Bound | Current value |
|---|---:|
| Explicit source files | 1–128 |
| Individual file size | At most 1 MiB |
| Total snapshot contents | At most 8 MiB |
| Snapshot manifest | At most 128 KiB |

Snapshots are published once per run into a private store outside the editable
workspace. Store/run directories use `0700`, manifests use `0600`, and the copied
tree uses `0555` directories and `0444` files. Only the tree is mounted read-only
into the container; its private parent, manifest, review store and Ledger are
not mounted. The outer private directories prevent direct host access by other
ordinary users while allowing the mounted tree to be read by the non-root
container user.

The store verifies the exact tree, including unexpected/missing paths and file
digests, when loading or validating it. Existing run snapshots cannot be
overwritten through this API. The trusted host still controls its filesystem:
these permissions are not protection against a malicious host administrator or
same-UID process that can alter the stores.

All modules and test files required by the selected profile must be included in
the allowlist. For ordinary unittest discovery, include an importable `tests`
directory and its `tests/__init__.py`. Files outside the allowlist are not part
of this test revision and are not available inside `/workspace`.

## Fixed Docker test profile

```python
from aetheros.testing.backend import DockerTestBackend, TestLimits

backend = DockerTestBackend(
    image_id=admitted_image_id,  # Exactly "sha256:" plus 64 lowercase hex digits.
    socket_path="/var/run/docker.sock",
    command_id="python-unittest",
    limits=TestLimits(
        timeout_seconds=30,
        output_bytes=65536,
        memory_bytes=268435456,
        pids=64,
        cpus=1.0,
        tmpfs_bytes=16777216,
    ),
)

# Normally called by TestExecutionService after durable permit consumption.
result = backend.run(run_id=snapshot.run_id, snapshot_root=snapshot.root)
```

The only command profile is `python-unittest`. Its fixed Python arguments are:

```text
/usr/local/bin/python -I -B -u -m unittest discover -s tests -t . -p test_*.py
```

The container works in `/workspace`. Its entrypoint is explicitly overridden to
`/usr/bin/env`, with a fixed `-i` command that sets only PATH and TMPDIR before
executing Python. Every image environment variable is explicitly cleared at
container creation as well, before a dynamic loader or init process can consume
it. This includes image variables such as `LD_PRELOAD`; clearing only Python's
environment after startup would be too late.

The host does not accept a shell snippet, arbitrary argv, arbitrary command
profile, test-selected image, environment injection or a host execution fallback.
Backend policy is an immutable private configuration with read-only public
properties. Runtime image, limits, executable and socket cannot be replaced on
an existing backend instance. A policy change requires a new backend and a new
reviewed action; the service rechecks its descriptor digest at the guarded
execution boundaries.
The trusted runtime image must already contain the required interpreter and
dependencies. No package installation or dependency download occurs during the
test attempt.

### Host and daemon requirements

The backend requires a **Linux host** and a local Linux Docker daemon reachable
through an absolute UNIX socket path. Docker Desktop VM mounts, remote contexts,
TCP daemons and non-Linux hosts are outside this backend's supported boundary.
The host provisions and admits the image and Docker executable. The daemon and
kernel remain trusted infrastructure.

Preflight requires cgroup v2, effective memory/swap/CPU/PID limit support and the
daemon's built-in default seccomp profile. The CLI uses an explicit local host
argument, a private empty Docker configuration directory and a minimal process
environment. Host Docker contexts, authentication configuration and API-key
environment variables are not inherited.

The created container is inspected before it starts. The backend verifies the
effective command, image/attempt identity, environment, mounts, user and resource
settings against the admitted configuration:

| Control | Enforced setting |
|---|---|
| Image | Immutable local image ID; `--pull=never` |
| Identity | Non-root `65534:65534` |
| Network | `none`; independent network namespace |
| Root filesystem | Read-only |
| Source data | Exactly one nonrecursive read-only bind to `/workspace` |
| Temporary files | Private size-limited `/tmp`, `noexec,nosuid,nodev` |
| Privilege | Drop all capabilities; no-new-privileges; default seccomp |
| Resources | Explicit CPU, memory, equal memory+swap and PID limits |
| Other namespaces | Private cgroup namespace; no host PID/IPC/UTS sharing |
| File descriptors/core dumps | `nofile=256:256`, `core=0:0` |
| Lifecycle | Init enabled; no automatic restart; no image healthcheck |
| Daemon logs | `none`, so test output is not spooled to an unbounded daemon log |

Implicit image `VOLUME` declarations and extra writable/host mounts are rejected.
The Docker socket, source workspace parent, host home, credentials, Ledger and
evidence store are never mounted into the test container.

| Limit | Default | Admitted range |
|---|---:|---:|
| Test wall time | 30 seconds | 1–300 seconds |
| Combined stdout/stderr capture | 64 KiB | 1 KiB–1 MiB |
| Memory and memory+swap | 256 MiB | 64 MiB–2 GiB |
| PIDs | 64 | 8–256 |
| CPU quota | 1 CPU | 0.1–2 CPUs |
| `/tmp` size | 16 MiB | 1–64 MiB |

Each Docker control command is separately bounded to 10 seconds and 512 KiB of
combined output. Closing output pipes early cannot bypass the test deadline.

## Outcome, cleanup and UNKNOWN

The backend creates a named container, verifies it, attaches to a single start,
inspects the terminal state, removes the container and confirms its absence.
The container name is `aetheros-test-<run_id>`, with run and random attempt labels.
An existing name is never adopted or restarted. A lost create acknowledgement
allows cleanup only after an exact match to this invocation's attempt identity.

On timeout or output overflow, the supervisor kills the CLI process group,
requests container termination, waits within a control bound and inspects its
state. A kill acknowledgement alone is not sufficient terminal evidence.

| Backend status | Required evidence |
|---|---|
| `passed` | Exit 0, no OOM, confirmed terminal state and confirmed cleanup |
| `failed` | Nonzero exit, confirmed terminal state and confirmed cleanup |
| `timed_out` | Supervisor deadline exceeded, confirmed terminal state and cleanup |
| `output_limit` | Combined output exceeded its limit, confirmed termination and cleanup |
| `unknown` | Execution, transport, identity, terminal state or cleanup remains unconfirmed |

`TestBackendResult` binds `run_id`, `image_id`, `backend_digest`, container name/ID,
exit code, bounded stdout/stderr, duration, OOM indication, reason code and the
termination/cleanup confirmations. Its `from_dict()` accepts the closed report
shape and rejects inconsistent success evidence. A zero exit with unconfirmed
cleanup cannot become `passed`.

**The wall-time limit is host-supervised, not a durable deadline after host
failure.** If the supervisor crashes or cannot reach the daemon, a container may
remain running. Its configured resource/network/filesystem controls still apply,
but this phase does not claim automatic cleanup or a hard wall-time bound across
host failure. The host operator must inspect the recorded run/container identity
and available evidence on the trusted host, determine ownership and actual
state, and perform any required cleanup through the host's operational process.
There is no automatic takeover, automatic UNKNOWN reconciliation, or recovery
command that restarts a claimed run.

At the service level, exceptions after claiming a run also retain uncertainty.
For example, a preflight error after permit consumption is not evidence that
tests ran and failed. A report-publication or Ledger-settlement failure likewise
does not authorize another dispatch. Available backend evidence may be retained
even when the service outcome is `unknown`.

## Trusted-host service API

The host supplies the existing `TaskOrchestrator`, original `WorkspaceSpec`,
`WorkspaceReviewStore`, Harness and completed source task. All private stores
must be outside the editable workspace.

```python
from datetime import datetime, timedelta, timezone
from aetheros.security.approval import decide
from aetheros.tasks.test_execution import TestExecutionService
from aetheros.testing.evidence import TestEvidenceStore
from aetheros.testing.snapshot import SnapshotStore

tests = TestExecutionService(
    tasks,
    SnapshotStore(private_snapshot_directory),
    TestEvidenceStore(private_evidence_directory),
    backend,
    workspace=workspace,
    review_store=review_store,
)

proposal = tests.prepare(
    completed_edit_task_id,
    harness=harness,
    expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
)

# The host presents the exact snapshot, image/command/limits and action for
# independent owner review. These values come from that actual host decision.
receipt = decide(
    proposal.approval_request,
    actor_id=owner_id,
    action_digest=proposal.action.action_digest,
    approve=owner_approved,
)
tests.record_decision(proposal, receipt)
result = tests.execute(proposal, receipt)
historical_result = tests.read_result(proposal.run_id)
```

Approval receipts remain trusted-host inputs, not authenticated browser/API
requests. The host must bind them to the actual owner; this API is not a login,
identity-verification or approval UI service.

`record_decision()` is optional before `execute()`; execution can atomically
record the first exact decision and claim. A stored decision is immutable.
Denied attempts become `denied` without starting Docker or creating test output.

Before a run is claimed or receives execution authority, a fresh host with the
same original workspace and admitted backend policy can call
`restore(run_id)` and `decision(run_id)`. The service validates the persisted
proposal, source task/effect heads and snapshot. Claimed, completed, denied and
UNKNOWN runs cannot be restored for execution. `read_result(run_id)` reads a
terminal result without requiring Docker to run or current policy to match the
historical backend. It returns `TestRunResult(run_id, status, evidence_digest,
report)`; an unknown result may have no report when execution/evidence creation
was interrupted.

## Private evidence and retention

`TestEvidenceStore.save(report)` validates a closed, identity-bound report and
returns its envelope digest. `load(run_id, expected_digest=...)` verifies the
stored bytes and returns `TestEvidence(report, digest)`. Reports contain source
task/effect/artifact IDs, Harness/workspace/snapshot/revision digests, backend
descriptor, action digest, completion time and the typed backend result.

The private store uses `0700` directories and `0600` regular single-link files,
no-follow opens, directory identity checks, bounded reads, immutable publication
and file/directory fsync. The envelope is limited to 8 MiB so bounded captured
output still fits after JSON escaping. Raw source is held in
the snapshot and bounded stdout/stderr in the private report; neither is copied
into Ledger events. Ledger summaries retain status and evidence/revision/Harness/
backend digests. Artifact publication precedes a visible terminal reference.

Reports and snapshots are plaintext. Automatic retention/garbage collection and
application-layer encryption/key management remain follow-up work. Operators
must preserve artifacts referenced by live or historical runs and by unresolved
UNKNOWN attempts. An interrupted publication can leave an inert unreferenced
artifact; this phase does not silently delete it or reinterpret it as a result.

## Cloud validation and image provenance

The dedicated `Isolated test execution · Docker` job uses a Linux GitHub-hosted
runner. It initializes the reviewed Hermes worker, provisions a trusted test
image and runs `scripts/aetheros_test_execution_probe.py`.

For CI sampling only, `python:3.13-slim-bookworm` discovers an upstream base.
The job resolves its repository digest before building with
`scripts/ci/test-runtime.Dockerfile`; the build uses the resolved digest and
network-disabled build steps. The backend then receives only the resulting
immutable `sha256:` image ID. The tag itself is never execution authority.

CI records the sampled tag, resolved base repository digest, base/image IDs,
architecture, OS and build recipe in `runtime-provenance.json`. A later CI run
may discover a different base; this is not a cross-run image pin or bit-for-bit
reproducibility claim. A deployment should separately review and retain its
approved base/runtime image identity.

Artifacts are uploaded under `isolated-tests-docker`:

- `artifacts/isolation/runtime-provenance.json`
- `artifacts/isolation/test-execution.json`

The probe covers the real reviewed edit followed by separately approved tests,
successful and nonzero command exits, timeout, output limits and cleanup. Its
fixtures check non-root execution, private network namespace, blocked access to
a host listener, host-secret absence, read-only snapshot/root filesystem and
temporary-file access. The report records the actual checks and outcomes; mock
contracts alone do not establish real container containment.

## Interpretation limits and next work

- Exit 0 means the admitted command exited successfully. It does not establish
  test-suite honesty, coverage, meaningful assertions or even a nonzero test
  count. A task-level benchmark needs independently reviewed tests and outcomes.
- Snapshot evidence certifies only the listed file contents tested in that run,
  with that Harness/runtime policy. It does not certify an entire repository or
  a source workspace modified after capture.
- Linux containers share a trusted kernel and daemon. These controls are not a
  VM boundary, a proof against kernel escapes, or protection from a hostile host
  administrator. No host-execution fallback weakens an unsupported configuration.
- Model-generated proposals, authenticated UI/service, product GitHub connector
  and the full Issue-to-PR workflow remain pending. Development PRs pushed by
  maintainers are not evidence of that product connector.
- This test workflow adds no second Agent runtime, unrestricted terminal tool,
  model calls, dynamic dependency installation or automatic UNKNOWN replay.

Next, Phase 1.4 can bind an approved GitHub delivery action to the exact reviewed
diff and these test artifacts, while preserving the separate authorization and
uncertain-effect handling already present in the Effect Kernel.

## Implementation references

- [Snapshot capture and validation](../aetheros/testing/snapshot.py)
- [Docker backend](../aetheros/testing/backend.py)
- [Private test evidence](../aetheros/testing/evidence.py)
- [Approved test service](../aetheros/tasks/test_execution.py)
- [Real execution probe](../scripts/aetheros_test_execution_probe.py)
- [Docker create reference](https://docs.docker.com/reference/cli/docker/container/create/)
- [Docker run reference](https://docs.docker.com/reference/cli/docker/container/run/)
