# Phase 1.4.1 — Issue-linked delivery and one-shot live acceptance

## Outcome and evidence status

Phase 1.4.1 connects a GitHub Issue to the existing reviewed edit → isolated
tests → separately approved draft-PR workflow. Intake creates a task owned by
the trusted host and an immutable association with the selected Issue snapshot.
Delivery approval includes that association alongside the exact repository,
tested source, Git objects and proposed PR. The Issue body never grants tool
authority or substitutes for an owner decision.

This phase also fixes a real Harness data-loss bug: coercing mapping keys with
`str()` could collapse distinct policy entries. A separate live acceptance
workflow is implemented to reproduce the historical defect, apply one reviewed
replacement through Hermes, run the eight regressions in Docker and invoke the
production GitHub writer once.

**Actual live writer outcome: pending verification.** The workflow's presence,
local contract results, simulated PRs and the development PR are not evidence
that this live acceptance succeeded. The final immutable Actions URL,
implementation/baseline SHAs, provider identities and settlement result must be
recorded in the evidence table below.

| Layer | What this phase provides | Evidence boundary |
| --- | --- | --- |
| Issue source | Strict read-only client, private snapshot, atomic task association and offline readback | Source text is untrusted; the host chooses owner, goal and Harness. |
| Delivery | Version 2 Issue provenance, exact approval binding and current-source checks before mutations | GitHub observations are not a remote atomic lock. |
| Standard integration probe | 20 checks using real pinned Hermes/Docker and a simulated GitHub peer backed by real Git objects | No live GitHub write or model invocation. |
| Standard HTTPS probe | Five checks, normally nine GETs, including actual Issue #13 identity and digest | Read-only permissions; no product publication. |
| Separate live acceptance | Fixed owner/manifest/event admission, real Hermes/Docker and production writer | Actual result pending verification; no authenticated end-user UI or model-generated proposal. |

The [Phase 1.4 document](PHASE_1_4_GITHUB_DELIVERY.md) remains the historical
description of the original delivery protocol. This document describes the
Issue extension and its additional acceptance gate.

## Read-only Issue intake

[`GitHubIssueClient`](../aetheros/integrations/github/issues.py) uses the same
admitted transport contract as the GitHub delivery connector. Its immutable
policy selects the exact repository full name and numeric ID. Reading an Issue
performs a repository check, an Issue GET and a second repository check.

The repository must match both configured identities, have Issues enabled and
be neither archived nor disabled. The Issue response must have positive numeric
identifiers, the requested number, exact GitHub.com/API source URLs, validated
state/author/timestamp fields and bounded text. A response containing a
`pull_request` field is rejected even when its value is null. A transferred
source or mismatched URL cannot be treated as the selected Issue.

The frozen snapshot includes repository identity, Issue ID/number/URL,
title/body, state, author ID/login, created/updated timestamps and locked state.
Its SHA-256 digest covers the entire canonical snapshot. A null body becomes
an empty string. Titles are limited to 256 characters and 1,024 UTF-8 bytes;
bodies are limited to 256 KiB. Invalid types, noncanonical timestamps and
unexpected control characters fail validation. The client follows no comments,
attachments or linked URLs, performs no provider mutation and never retries a
failed read automatically.

The client may read a closed Issue for inspection. Creating a task or admitting
delivery requires an open Issue. In particular, the standard read-only HTTPS
probe does not break merely because its selected Issue is later closed.

### Source data and host authority

An Issue title, body or author is not an authenticated AetherOS principal.
Instructions inside that source cannot choose the task owner, replace the
Harness, enable a capability, select a credential or approve a mutation.
`GitHubIssueService.create_task()` requires the host to supply `user_id`, `goal`
and the exact `HarnessSpec` explicitly.

The original title/body and author information are stored in a private
`DeliveryArtifactStore` outside the editable workspace. The Ledger reference
contains closed metadata and digests. Private permissions and integrity checks
do not encrypt those files or protect against a host principal able to rewrite
both private storage and the Ledger. The original snapshot remains data to be
reviewed and escaped in any future UI.

### Atomic task association

[`GitHubIssueService`](../aetheros/tasks/github_issue.py) first persists and
checks the private artifact. One `append_batch()` transaction then records:

| Stream | Initial event | Bound content |
| --- | --- | --- |
| `task:<task ID>` | `task.created` | Host owner, explicit goal and Harness digest. |
| `github-issue:<task ID>` | `github.issue_bound` | Task/owner/goal/Harness, repository/Issue identities, snapshot/client digests and private artifact reference. |

Both streams must still have the genesis head. The transaction creates both
facts or neither; another process cannot create the same task identity first
and then receive an association by accident. Existing tasks cannot be
retrofitted through this API, and an existing binding cannot be replaced.
Separate explicit tasks can refer to the same Issue: this is not global
semantic deduplication.

Filesystem publication and SQLite are not one transaction. A failure after
artifact publication can leave an unreferenced private file, never a task with
half an admitted association. If the caller loses a commit acknowledgement,
it should inspect the same task ID; an automatic replacement task is not an
accepted recovery action.

`read(task_id)` verifies the single binding event, artifact digest and original
`task.created` identity. Subsequent legitimate edit/test task state does not
erase the original association. This read performs no HTTP request.
`verify_current(binding)` separately reads GitHub and requires the exact same
open snapshot under the admitted client policy. It does not replace the stored
snapshot when GitHub has changed.

## Issue-bound delivery protocol

`GitHubDeliveryService(..., issue_service=issues)` requires the Issue service and
test service to use the same `SQLiteEventStore` object. The Issue artifact store
must be outside the editable workspace. If the task has an Issue stream, a
missing source service is an error; delivery cannot silently become unbound.

Version 2 review payloads carry a strict `source["issue"]` reference. It binds:

- Task/owner identity, explicit goal digest and Harness digest.
- Repository full name/numeric ID and Issue numeric ID/number/URL.
- Original Issue snapshot digest and immutable client-policy digest.
- Private artifact ID/digest and binding stream ID/head.
- The existing passed-test evidence, tested snapshot/revision, original edit
  evidence and exact delivery plan through the same action digest.

The Issue stream head joins the source/test/effect heads in the delivery CAS
guards. Decoding the persisted review validates those relationships again;
changing a reference or transplanting it between tasks cannot preserve the
approved action. An unbound task's absent association is also guarded against
a source appearing concurrently.

Original version 1 unbound reviews retain their original schema and tool
identity. They remain readable without a migration that rewrites approved
history. Issue-linked reviews use version 2 and require the complete strict
reference; there is no permissive compatibility path for malformed bindings.

The PR body receives a deterministic provenance block containing the source
Issue URL, snapshot SHA-256 and passed-test evidence SHA-256. Original Issue
title/body/author text is not copied into that block. The full PR text remains
part of the approved private plan. Result evidence retains the Issue reference
and the existing mutation-journal binding.

### Freshness and concurrent remote changes

The service verifies the current Issue at three boundaries:

1. While preparing the delivery review.
2. Before committing the execution claim for an approved attempt.
3. Before each of the five possible mutations: blob, tree, commit, new branch
   and draft PR.

An Issue edited or closed after review is rejected before claim with no remote
write. If a change is detected after earlier mutations, the remaining sequence
stops and preserves the uncertain/partial attempt. It does not refresh the
Issue, change the approved action or automatically obtain another permit.

GitHub offers no transaction spanning an Issue read and the subsequent POST.
An authorized remote actor can change the Issue in that interval. These checks
provide evidence at explicit boundaries, not a lock or a guarantee that the
Issue remains unchanged forever. A successful PR response is not followed by
a new Issue timestamp check: creating the PR can itself change Issue timeline
metadata. The approved original snapshot remains the historical source.

Existing guarantees still apply: each write requires a durably consumed
one-shot permit and progress marker; a complete attempt has five mutations
and ten before/after events; refs are create-only; there is no update, merge,
automatic retry, rollback deletion or adoption of uncertain remote state.
`observe()` performs reads and records a separate observation. MATCHED never
rewrites an earlier UNKNOWN or grants another execution attempt.

`restore()`, `record_decision()`, Issue `read()` and historical `read_result()`
do not call GitHub. Historical reading verifies original artifacts, review,
journal and settlement evidence without requiring Docker execution or the
Issue's current state. It cannot establish the PR's current remote state.

## Trusted-host API

The following extends an already configured host with a private root, a
repository policy and a `TaskOrchestrator`. Editing, tests and delivery retain
their separate review/decision steps.

```python
from aetheros.delivery import DeliveryArtifactStore
from aetheros.integrations.github import GitHubConnector, GitHubIssueClient
from aetheros.tasks.github_delivery import GitHubDeliveryService
from aetheros.tasks.github_issue import GitHubIssueService

issues = GitHubIssueService(
    tasks,
    DeliveryArtifactStore(private_root / "issues"),
    GitHubIssueClient(repository_name, repository_id, admitted_transport),
)
binding = issues.create_task(
    selected_issue_number,
    user_id=host_owner,
    goal=host_reviewed_goal,
    harness=exact_harness,
)
task = tasks.get_task(binding.task_id)
original_source = issues.read(task.task_id)  # Offline, no authority from body.

# After the separately reviewed edit and passed approved test execution:
delivery = GitHubDeliveryService(
    tests,
    DeliveryArtifactStore(private_root / "delivery-reviews"),
    DeliveryArtifactStore(private_root / "delivery-results"),
    GitHubConnector(repository_name, repository_id, admitted_transport),
    issue_service=issues,
)
```

The host supplies authenticated context if its application has one. These APIs
and `decide()` receipts do not implement that authentication themselves.

## Real Harness bug and the acceptance baseline

Before this phase, the [Harness policy freezer](../aetheros/harness/schema.py)
converted every mapping key with `str()`. For example, a policy containing both
integer `1` and string `"1"` lost one entry during freezing. The resulting
immutable policy and digest described the collapsed value instead of rejecting
ambiguous input. Reversing insertion order could change which entry survived.

The fix recursively requires string mapping keys and preserves each valid key.
It covers the four policy fields and mappings nested in lists or tuples. It
does not change valid string-key serialization/digests or loosen immutability.

[`test_harness_policy_keys.py`](../tests/test_harness_policy_keys.py) contains
eight regression test methods:

| Regression | Purpose |
| --- | --- |
| Invalid keys in all policy fields | Reject boolean, integer, null and tuple keys. |
| Invalid keys in nested mappings | Enforce the same rule below the root. |
| Mappings inside lists and tuples | Prevent containers from bypassing validation. |
| Colliding keys in both insertion orders | Reproduce the original silent data loss. |
| Valid policy digest compatibility | Preserve a captured valid digest and insertion-order independence. |
| String keys resembling other types | Keep valid distinct strings without coercion. |
| Mutation of original/exported objects | Preserve frozen content and digest after caller changes. |
| Deep immutability | Reject mutation throughout all frozen policy structures. |

The live acceptance baseline uses the reviewed Phase 1.4.1 implementation tree,
with `aetheros/harness/schema.py` restored to its affected bytes from historical
commit `7079d3f086fe0b214f53a52583dddd8b2f0719ae`. It includes these eight tests
and an empty test-package initializer. This deliberately
keeps a reproducible defect in the acceptance baseline; it does not remove the
fix from the development implementation. The actual accepted product change
is only that schema file relative to the prepared baseline. The same tests
must expose the old defect and pass after the reviewed replacement.

## One-shot live acceptance

[`scripts/aetheros_live_github_acceptance.py`](../scripts/aetheros_live_github_acceptance.py)
is a narrow host adapter. The separate
[`One-shot live GitHub acceptance` workflow](../.github/workflows/github-live-acceptance.yml)
accepts only the fixed repository/owner/Issue #13 and a newly created
`acceptance/phase141-live-<UUID>` branch on Actions attempt 1. A strict
`acceptance/live-request.json` manifest binds the baseline branch/SHA, Issue
digest, selected-file digests, original source digest, complete replacement
and PR/commit metadata. The Python adapter independently validates the actual
Actions event, sender/repository numeric identities and workflow/ref/SHA
context; the YAML condition is not its only gate.

The admitted sequence reads the exact remote baseline and Issue using the
production HTTPS transport, copies only selected files into the private
workspace, and runs the baseline regressions in actual Docker. That suite must
reproduce the key-collision failure. The pinned real Hermes registry worker
then performs the reviewed single-file replacement, followed by a separately
approved `TestExecutionService` run of the same eight tests. Only a settled
passed test permits preparation of a separately reviewed delivery.

Capability admission and edit/test/delivery approvals are distinct trusted-host
decisions bound to the owner-reviewed manifest and exact actions. The sequence
does not ask an LLM to plan or generate code. It exercises the Hermes tool seam,
Docker boundary and product connector, not the complete Hermes Agent Loop or
an authenticated end-user approval application.

The live job alone requests `contents: write`, `pull-requests: write` and
`issues: read`. GitHub's repository Actions setting allowing PR creation can
still reject the ephemeral `GITHUB_TOKEN`. The adapter does not change that
setting, broaden credentials or repeat an uncertain write. A branch may exist
before a PR request is rejected; any remaining objects and UNKNOWN result must
be reported as observed, not replaced by a fabricated success.

Each attempt records bounded status/digest evidence before I/O and preserves
sanitized HTTP method/stage/status. The public artifact
`phase141-live-acceptance-<run ID>` contains `report.json` and
`runtime-provenance.json`. It excludes raw Issue/source/test text, tokens and
the private Ledger/stores. Those stores are local to the temporary runner;
the public summary is not a recovery backup. The adapter does not claim global
exactly-once behavior across manually deleted/recreated launch branches.
Recreating a consumed launch branch is not an admitted retry.

### Actual run evidence

| Evidence | Recorded value |
| --- | --- |
| Live writer acceptance status | **Pending verification.** |
| Prepared acceptance manifest ID | `afbe9911-629e-41c3-a3c7-285b5754f399`; preparation does not establish execution. |
| Selected Issue snapshot digest | `a9cc7df02a8023ab0f67a443fa740275f5ad11dad6acca0919f150128cb18632`; the live reader must observe the same open source. |
| Implementation SHA and immutable Actions URL | Pending the actual run. |
| Prepared baseline branch and SHA | Pending the actual run; must preserve the historical schema and eight regressions. |
| Baseline failure and post-edit passing Docker evidence | Pending the actual run; report container identities, snapshot/result digests and cleanup. |
| GitHub write attempts and final HTTP stage/status | Pending the actual run; report even a blocked or partial attempt. |
| Exact product branch/commit/tree and draft PR identity | Pending observed provider evidence; no merge is part of this acceptance. |
| Local settlement and later read-only observation | Pending the actual run; an observation cannot upgrade UNKNOWN. |

## Verification and remaining work

The local implementation gate completed **566 tests in 20.717 seconds** with
Ruff and `git diff --check` passing. Separately, the actual pinned Hermes
registry probe passed **12 checks** and its actual workspace worker probe
passed **11 checks** locally. These are implementation/registry results, not
evidence of actual Docker execution or GitHub POSTs. Cloud CI and the live
writer acceptance remain pending verification.

Deterministic contracts cover intake validation, untrusted text, atomicity,
duplicate tasks, restarts, source drift, private artifact integrity and closed
reference schemas. Delivery contracts exercise source substitution, cross-task
or cross-repository bindings, missing source readers, mutation-boundary checks,
old version compatibility and offline readback. The eight Harness regressions
are independent of the delivery check count. Any subsequent test additions and
immutable cloud outcomes should be reported from their actual release run.

The standard integration and HTTPS probe scopes are described in
[CI Artifacts](CI_ARTIFACTS.md). A local run that substitutes `ControlledBackend`
or `FileClient` checks plumbing only and must not be reported as actual
Hermes/Docker execution. A successful live acceptance, when verified, would
establish one bounded owner-prepared Issue-to-PR case; it would not establish a
general autonomous coding benchmark.

Remaining product work includes authenticated intake and approval UX, admitted
model-generated proposals, broader Hermes dispatch coverage, realistic task
evaluation, managed credentials, encrypted artifact lifecycle and operational
handling of partial remote effects. Model-visible tools remain disabled until
their admission gates pass. Updates to existing PRs, merges and cleanup require
separate explicit contracts.

## Implementation references

- [Issue client and snapshot](../aetheros/integrations/github/issues.py)
- [Atomic Issue task service](../aetheros/tasks/github_issue.py)
- [Versioned delivery service](../aetheros/tasks/github_delivery.py)
- [Issue contracts](../tests/test_github_issue.py)
- [Harness regression contracts](../tests/test_harness_policy_keys.py)
- [Standard integration and HTTPS probes](../scripts/aetheros_github_delivery_probe.py)
- [Security invariants](../SECURITY.md)
- [Technology coverage](TECHNOLOGY_COVERAGE.md)
