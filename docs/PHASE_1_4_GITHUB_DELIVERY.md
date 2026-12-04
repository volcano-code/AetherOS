# Phase 1.4 — approved GitHub draft PR delivery

Phase 1.4 adds a narrow delivery workflow for a completed workspace edit that has
passed the separately approved isolated test workflow. A trusted host prepares
the exact repository change and PR text, obtains a new owner decision, and
executes one bounded attempt to create Git objects, a new branch, and a draft PR.
Hermes remains the sole Agent Runtime. This service does not introduce a model
loop or enable model-visible tools.

The implementation is deliberately narrower than the roadmap's complete
Issue-to-PR objective. Issue ingestion, live model-generated proposals,
authenticated approval UI, updating existing PRs, and live GitHub write
acceptance are not completed by this phase. The cloud probes distinguish actual
GitHub HTTPS reads from simulated writes backed by real local Git objects.

## Implementation map

| Component | Responsibility |
| --- | --- |
| [`aetheros/tasks/github_delivery.py`](../aetheros/tasks/github_delivery.py) | Source/test provenance, immutable review, exact decision, one-shot dispatch, mutation journal, result reading, and read-only observation. |
| [`aetheros/integrations/github/connector.py`](../aetheros/integrations/github/connector.py) | Fixed-repository GitHub transport and typed Git objects, plans, publications, and observations. |
| [`aetheros/delivery/artifacts.py`](../aetheros/delivery/artifacts.py) | Private immutable review and result artifacts, bounded canonical JSON, digest verification, and durable publication. |
| [`scripts/ci/github_fixture.py`](../scripts/ci/github_fixture.py) | REST-shaped provider simulator with independent local Git object creation and fault injection. |
| [`scripts/aetheros_github_delivery_probe.py`](../scripts/aetheros_github_delivery_probe.py) | Real Hermes/Docker workflow with simulated GitHub writes, fresh-process recovery, and a separate real read-only HTTPS mode. |

## Admission: what a passed test result authorizes

A passed test is input evidence. It does not itself authorize a GitHub write.
Delivery requires a separate exact action approval, and preparation checks all
of the following:

1. The source task contains exactly one completed reviewed workspace edit, with
   the expected Harness, owner, workspace descriptor, review artifact, and
   successfully settled source effect.
2. The selected test run is durably completed with status `passed`, a matching
   successful effect/action, and the exact evidence artifact recorded by the
   test workflow. FAILED, UNKNOWN, merely prepared, and unsettled runs are not
   eligible.
3. The independent test snapshot still validates against its manifest and
   original identity. The evidence, snapshot digest, snapshot revision, source
   artifact, source/test stream heads, and Harness are bound into the delivery
   action.
4. The configured GitHub repository matches its exact full name and numeric
   repository ID. The requested base branch resolves to the captured parent
   commit, and the relevant complete tree nodes and selected blobs match their
   Git hashes.
5. Every file in the tested snapshot has a corresponding regular remote file.
   The edited path's parent content must match the source review's
   `before_digest`; every other tested path must match its snapshot SHA-256.
   The delivery path must be the reviewed edit path, and the replacement must
   match both the approved edit and the tested `after_digest`.

The fifth check is essential. A passing test that used a different helper file
must not be attached to a PR whose helper has different contents. The complete
parent repository need not be in the test snapshot, however. Unselected files
are preserved in the Git tree, and the result makes no claim that they were
tested. Exit zero is evidence for the fixed command and selected snapshot;
tests may still be incomplete, empty, or incorrect.

The snapshot `revision` is a SHA-256 digest of its selected-file manifest. It is
not the parent Git commit SHA or a whole-repository test certificate.

## Immutable plan and review material

`GitHubDeliveryPlan` is a frozen typed value. It contains the captured base
repository/branch/commit/tree, selected file contents and relevant tree nodes,
one existing-file replacement, PR title/body, and fixed commit author,
committer, and timestamp. Author and committer use the same explicitly supplied
identity and canonical UTC seconds in this profile.

The plan derives:

- A new branch named `aetheros/pr-<run UUID>`.
- The exact replacement blob SHA.
- The expected complete root tree SHA, replacing only that one path and
  preserving all other tree entries and modes.
- The expected commit SHA from the approved tree, sole parent, identity,
  timestamp, and message.
- A SHA-256 digest of the entire canonical plan.

The commit message and PR body include the delivery UUID. These markers aid
correlation; matching a marker alone is never sufficient proof of delivery.
The connector also verifies exact contents, repository identities, refs, and
object hashes.

Git object identities use the SHA-1 Git format supported by this profile.
Approval, plan, evidence, and Event Ledger bindings use SHA-256. Repositories
using a different Git object format are not admitted by the current connector.

The host should display the destination repository, base branch and parent
commit, generated head branch, exact file change, full PR text, commit identity,
and referenced test evidence before recording a decision. A prepared Python
object is reviewable host data; this release does not provide an authenticated
approval screen.

### Private artifact storage

The review artifact stores the complete action and plan. The result artifact
stores the publication receipt, test-evidence reference, action/plan/connector
digests, and the final mutation-journal head/count. They use separate
`DeliveryArtifactStore` directories outside the editable workspace.

Each store pins the private directory identity and requires owner-only `0700`
directories and `0600` regular, single-link files. Reads reject unsafe paths,
file-type or permission drift, unexpected identity, duplicate JSON keys,
non-finite values, noncanonical encoding, and digest mismatch. Publication
syncs the file, publishes without overwriting an existing run artifact, and
syncs the directory. Repeating a save is allowed only for identical bytes and
finishes the durability sync.

Each encoded artifact is limited to **2 MiB**. The artifact contains selected
base text as well as replacement text and tree metadata, so this limit can
reject a plan even if its individual files fit the connector's larger aggregate
file allowance. Oversized reviews fail during preparation, before approval or
remote writes.

Artifacts remain plaintext on the trusted host. Private filesystem permissions
do not provide encryption or protection from another process with the same
filesystem authority. Encryption/key management, retention, deletion, and
garbage collection remain deployment work. Raw source, PR text, test output,
and credentials do not belong in delivery Ledger payloads.

## Durable lifecycle

Preparation saves the review before atomically appending the effect intent and
`github.prepared` event, guarded by the exact source/test heads and empty
delivery/progress streams. It grants no permit and sends no GitHub mutation.

An approval receipt must match the request ID, action digest, owner, decision,
and deciding owner. A persisted decision is immutable. The host then atomically
records the approved decision, if not already present, and `github.claimed`.
Only one competing dispatcher can acquire that claim.

The existing Effect Kernel issues and consumes a one-use permit before invoking
the connector. Source/test provenance, the original claim, connector policy,
and progress stream remain guarded. The service revalidates the private review
and snapshot, captures the connector, and checks its policy digest immediately
before invocation. The connector separately rejects transport-policy drift
before each request.

| Stream | Contents |
| --- | --- |
| `github-delivery:<run UUID>` | Prepared review reference, exact owner decision, claim, and one terminal completion/denial/uncertainty record. |
| `effect:<run UUID>` | Existing Effect Kernel intent, permit, dispatch-started, and settlement or UNKNOWN. |
| `github-steps:<run UUID>` | Strict before/after journal for the fixed five create operations. |
| `github-observations:<run UUID>` | Later read-only observations, preserving original attempt history. |

The source edit and test streams remain unchanged by delivery. They are guarded
provenance, not reused as a second execution stream.

### Exactly five possible mutations

One admitted attempt has this fixed order:

| Stage | GitHub operation | Required identity check |
| --- | --- | --- |
| `blob` | Create replacement blob | Returned blob SHA equals the approved replacement bytes. |
| `tree` | Create tree from the captured base tree and one replacement | Returned root tree SHA equals the locally derived full tree. |
| `commit` | Create commit with one fixed parent and explicit metadata | Returned/read-back commit matches expected SHA, tree, parent, message, author, committer, and time. |
| `branch` | Create the new UUID branch | Returned ref and commit equal the approved head; an existing ref is never adopted or updated. |
| `pull_request` | Create a draft PR with `maintainer_can_modify=false` | Returned/read-back PR matches repository IDs, base/head refs and SHAs, title/body, draft/open/unmerged state, and exact URL. |

The durable `before` marker precedes each POST. An `after` marker follows its
validated response. Callback persistence failure stops subsequent writes. A
successful publication requires all ten journal entries in exact order, with
closed schemas, matching run/action identity and expected object hashes. The
last PR number must match the publication receipt. The result artifact binds
the journal head/count, and historical reading verifies that binding again.

The service also checks the approval's UTC expiry at each new mutation
boundary. If the window expires after an earlier step, it stops before issuing
the next POST and preserves the partial attempt as UNKNOWN. Expiry does not
cancel an already issued request or reverse objects that GitHub has created;
that request may complete after the window ends.

The connector has no update-ref, force-push, existing-PR update, merge, delete,
comment, or reviewer-request operation. It does not invoke a shell or accept an
arbitrary REST endpoint from model arguments.

### Result meanings

| Result | Meaning |
| --- | --- |
| `denied` | Exact owner denial recorded; no permit or connector write. |
| `rejected` | The connector rejected preflight before any mutation attempt; the workflow records a failed effect. |
| `published` | The exact draft PR and Git objects were observed and validated, complete progress/result evidence was persisted, and the effect and workflow settled successfully. |
| `unknown` | An external write, acknowledgement, journal/result persistence, or final settlement could not be confirmed. The attempt cannot replay. |

A process crash may leave only a durable claim or `dispatch_started` marker,
without a terminal `github.unknown` event. That is still not an executable
pending review. `read_result()` reports the lack of durable terminal evidence;
`restore()` cannot grant it another attempt.

GitHub may have created a blob, tree, commit, branch, or PR before the host lost
the response. Likewise, the Effect Kernel can have a successful settlement
while the final workflow append failed. The service preserves that distinction
and does not fabricate workflow success. It never rolls back by deleting refs
or retries uncertain writes.

## Remote concurrency and observations

GitHub does not expose an atomic transaction covering repository/ref checks,
Git object creation, branch creation, and PR creation. The connector checks the
base and head around visible writes and again after PR readback. These are
observations, not a lock on the repository.

Both refs can move. A base advance can change the eventual PR comparison.
Another authorized writer can move the new head between its last pre-PR check
and the PR creation request. A draft PR can therefore exist before readback
detects a changed target and returns UNKNOWN. The fixed commit still identifies
the approved contents, but this release does not enforce immutable remote refs
or prevent another repository writer from racing it. The operator must inspect
any remaining remote objects. Later remote changes also do not rewrite a
historical publication receipt.

`observe(run_id)` performs reads only and appends a separate observation. Its
statuses are:

- `matched`: the current branch, expected commit, and exact open draft PR were
  observed and checked.
- `absent`: the expected ref and matching PR were not observed at that time.
- `diverged`: observed refs or PR candidates do not match the approved target.
- `unknown`: the read sequence could not establish one of those observations.

ABSENT cannot prove that an earlier request is not still in flight. MATCHED is
current provider evidence, not proof of past causality. Neither result changes
the original UNKNOWN state, issues a permit, resumes a partially executed
sequence, or authorizes a new delivery. The connector's `reconcile` name is an
alias for this read-only observation; it is not automatic effect reconciliation.

## Host APIs

The following assumes `tests` is the already configured
`TestExecutionService`, `passed_run_id` identifies a completed passed run, and
`private_root` is outside its editable workspace.

```python
from datetime import datetime, timedelta, timezone

from aetheros.delivery import DeliveryArtifactStore
from aetheros.integrations.github import GitHubConnector, GitHubHTTPTransport
from aetheros.tasks.github_delivery import GitHubDeliveryService

transport = GitHubHTTPTransport(token=credential_supplied_by_host)
connector = GitHubConnector(
    repository_full_name="owner/project",
    repository_id=configured_repository_id,
    transport=transport,
)
delivery = GitHubDeliveryService(
    tests,
    DeliveryArtifactStore(private_root / "delivery-reviews"),
    DeliveryArtifactStore(private_root / "delivery-results"),
    connector,
)
proposal = delivery.prepare(
    passed_run_id,
    harness=exact_harness,
    base_branch="main",
    title="Fix the reviewed behavior",
    body="Describe the change and the bounded test evidence being published.",
    commit_message="fix: correct reviewed behavior",
    author_name="Configured Host Author",
    author_email="configured-author@example.invalid",
    expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
)

# Present proposal.plan and the referenced test evidence for owner review.
request = proposal.approval_request
run_id = proposal.run_id
```

The host supplies the exact decision after that review:

```python
delivery.record_decision(proposal, owner_decision_receipt)

# A fresh process can reopen the same Ledger/private stores and current policy.
restored = delivery.restore(run_id)
decision = delivery.decision(run_id)
result = delivery.execute(restored, decision)

historical = delivery.read_result(run_id)  # No GitHub or Docker calls.
observation = delivery.observe(run_id)    # GitHub reads; no remote mutations.
```

`record_decision()` and `restore()` validate local provenance and policy but do
not call GitHub. Restoration only supports an unclaimed run with an untouched
effect intent. Historical reading validates stored review/result/journal and
settlement evidence; it does not require a matching current connector policy
or a usable Docker executable. It also does not revalidate the PR's current
remote state.

The `ApprovalRequest`/decision types are trusted-host receipts. Constructing a
receipt is not authentication, and these Python APIs must not be exposed
directly to untrusted clients as an approval service. Direct connector use also
does not provide Ledger enforcement; admitted product writes go through the
delivery service.

## Transport and deployment policy

`GitHubHTTPTransport` uses only `https://api.github.com` with TLS certificate
validation and REST API version `2026-03-10`. Each request uses a fresh HTTPS
connection, refuses redirects, accepts bounded JSON responses, and returns
fixed error codes without response bodies. It performs no application-level
automatic retry.

The token is explicitly injected into the transport and excluded from its
representation and policy descriptor. The transport does not load credentials
from the environment, Git configuration, netrc, a CLI session, or an HTTP proxy.
It supports anonymous reads, while POST requires an explicit token. Tokens
remain in trusted process memory; this release does not implement a credential
vault or rotation service.

For a deployment that enables actual writes, GitHub's permissions for the
selected operations must be configured by the host, including repository
Contents write and Pull requests write as applicable. A repository-scoped token
is preferable to a broader credential. This phase's CI deliberately supplies
only a `contents: read` workflow token to its read-only probe; it does not
request write permission or create real product PRs.

| Bound | Current value |
| --- | --- |
| Selected regular UTF-8 files | 1–128 |
| Individual selected file or replacement | 1 MiB |
| Replacement admitted by the current workspace-edit workflow | 16 KiB |
| Aggregate selected base content | 8 MiB |
| Relevant complete tree nodes | 64 |
| Entries per tree node | 2,048 |
| Repository path | 512 UTF-8 bytes, at most 16 components |
| Base branch name | At most 200 characters in the admitted subset |
| HTTP response | 2 MiB |
| Encoded review/result artifact | 2 MiB each |
| Socket-operation timeout | 1–30 seconds, default 10 |
| Mutations per admitted attempt | At most five; no retries |

The socket timeout is not a total request or workflow deadline. Slow progress
across multiple socket operations can take longer, and there is no independent
watchdog or host-crash cancellation guarantee. Host interruption leaves an
uncertain non-replayable attempt.

GitHub, the TLS trust store, the configured repository, and the injected
transport are trusted provider/host boundaries. A custom transport implements
the same descriptor and `request()` contract and must be admitted as trusted
host code. Policy pinning is not an OS sandbox for arbitrary Python adapters.

## Verification and what each probe establishes

The following are the required checks implemented in this phase. Actual run
counts, conclusions, and immutable CI URLs belong in the final published PR
and CI evidence; the existence of these checks does not itself establish a
passing cloud run.

### Deterministic contracts and Git-backed mutation simulator

Workflow contracts cover exact source/test/parent binding, owner approval,
denial, policy drift, concurrent claims, lost acknowledgements, immutable
artifacts, progress/result inconsistencies, offline reading, and non-replay.
Connector contracts check admitted data shapes, object identities, transport
failures, and observed remote drift.

The provider fixture uses local Git to independently construct and inspect
objects. It does not merely echo the connector's predicted SHA. This provides
evidence that the expected replacement tree and commit are real Git objects
and that unrelated files remain unchanged. Its HTTP-shaped responses and
mutation behavior are still a simulator; they do not establish GitHub's live
POST behavior, rate-limit behavior, token permissions, or service reliability.

### Real Hermes and Docker, simulated GitHub writes

The isolated-test CI job runs
`scripts/aetheros_github_delivery_probe.py` after provisioning the same admitted
Docker image as the Phase 1.3 probe. It exercises the pinned real Hermes edit
worker, an independently approved actual Docker test, durable delivery review,
fresh-process restoration, five simulated GitHub creates, a lost final
acknowledgement, read-only observation, and fresh-process historical reading
with no usable Docker binary and no GitHub requests.

The `isolated-tests-docker` artifact includes `github-delivery.json` alongside
the existing runtime provenance and isolated-test reports. This is a real
Hermes/test execution with a simulated GitHub provider. It makes zero live
model/provider calls and is not the full upstream Hermes suite.

### Actual GitHub read-only HTTPS

The separate `github-read-only` CI job invokes the probe with
`--read-only-github`. Its wrapper admits only GET, supplies the workflow's
contents-read token explicitly, checks the configured numeric repository ID,
reads the event's exact branch commit and selected README blob/tree, and builds
a plan locally. It never calls `publish()`.

The `github-read-only` artifact contains `read-only.json`. A successful run
demonstrates real HTTPS/repository/ref/tree/blob reading and local planning.
It does not demonstrate live creation of Git objects, a branch, or a draft PR.
The read-only wrapper obtains the CI credential from its explicitly configured
environment variable; this is probe setup, not implicit credential discovery
inside the product transport.

## Remaining product work

- Validate an explicitly authorized live product write against a suitable
  repository and record its immutable external evidence.
- Implement Issue ingestion and host task association before claiming the full
  Issue-to-PR workflow.
- Admit a narrow real model-generated proposal path only after the relevant
  Hermes dispatch/exclusion gates pass; default model-visible tools remain
  disabled.
- Add authenticated approval UX, credential management, retention, and
  operator handling for partial remote state.
- Introduce more edit profiles, updates to existing PRs, or additional
  connectors only with new explicit policy and evidence contracts.
- Evaluate realistic tasks and report task success, latency, cost, and failure
  recovery separately from deterministic contract counts.

Publishing AetherOS's own development PR through the assistant's GitHub tools
is development infrastructure activity. It is not evidence that this product
service has completed a live GitHub write.

## References

- [Phase 1.3 isolated tests and evidence](PHASE_1_3_ISOLATED_TEST_EXECUTION.md)
- [GitHub REST API versions](https://docs.github.com/en/rest/about-the-rest-api/api-versions?apiVersion=2026-03-10)
- [GitHub Git blobs](https://docs.github.com/en/rest/git/blobs?apiVersion=2026-03-10)
- [GitHub Git trees](https://docs.github.com/en/rest/git/trees?apiVersion=2026-03-10)
- [GitHub Git commits](https://docs.github.com/en/rest/git/commits?apiVersion=2026-03-10)
- [GitHub Git references](https://docs.github.com/en/rest/git/refs?apiVersion=2026-03-10)
- [GitHub pull requests](https://docs.github.com/en/rest/pulls/pulls?apiVersion=2026-03-10)
