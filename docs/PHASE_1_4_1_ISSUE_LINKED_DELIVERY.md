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

**Live product draft-PR creation is verified; the original writer report still
records a failed acceptance.** After owner confirmation of Actions PR-creation
permission, the fresh
[2026-12-07 run](https://github.com/volcano-code/AetherOS/actions/runs/47756967424)
reproduced the Harness defect in real Docker, completed the pinned Hermes edit,
passed the same eight Docker regressions and created
[draft PR #15](https://github.com/volcano-code/AetherOS/pull/15). All five POSTs
returned 201; delivery settled as `published` and the effect as `succeeded`.
Its subsequent read-only observation was `unknown` because the observer applied
full-detail validation to an incomplete PR-list summary, so the original
overall status remains `failed`.

The corrected observer separately rebuilt the exact approved plan and matched
that same PR in [run 47758799616](https://github.com/volcano-code/AetherOS/actions/runs/47758799616),
using 23 GETs and zero writes. This does not rewrite the original report or
settlement. The historical 2026-12-05 attempt, which received PR HTTP 403 after
creating its branch, remains **UNKNOWN** with its original evidence preserved.

| Layer | What this phase provides | Evidence boundary |
| --- | --- | --- |
| Issue source | Strict read-only client, private snapshot, atomic task association and offline readback | Source text is untrusted; the host chooses owner, goal and Harness. |
| Delivery | Version 2 Issue provenance, exact approval binding and current-source checks before mutations | GitHub observations are not a remote atomic lock. |
| Standard integration probe | 20 checks passed in both eight-job Cloud CI runs using real pinned Hermes/Docker and a simulated GitHub peer backed by real Git objects | No live GitHub write or model invocation. |
| Standard HTTPS probe | Five checks/nine GETs passed in both runs, including actual Issue #13 identity and digest | Read-only permissions; no product publication. |
| Separate live writer and follow-up | Real bug reproduction, Hermes edit, eight passing Docker regressions, five POST 201 responses and draft PR #15; corrected observer independently matched it with zero writes | Original 2026-12-07 report remains overall `failed` with delivery `published`, effect `succeeded` and observation `unknown`; the separate read-only report passed. No authenticated end-user UI or model-generated proposal. |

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

Each live acceptance baseline uses a reviewed Phase 1.4.1 implementation tree,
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
`issues: read`. The historical 2026-12-05 runner logged those effective scopes,
yet PR creation returned HTTP 403. GitHub also has
[repository/organization controls for Actions PR creation](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository#preventing-github-actions-from-creating-or-approving-pull-requests),
separate from the YAML permission declaration. That run did not inspect the
setting, so a particular policy restriction remains an inference about the
historical 403. The owner later confirmed Actions PR-creation permission before
authorizing the new 2026-12-07 manifest/UUID, baseline, launch and independent
approvals. Its five POSTs all returned 201. Neither run automatically changed
settings or credentials, retried an uncertain write, or repaired old objects.

Each attempt records bounded status/digest evidence before I/O and preserves
sanitized HTTP method/stage/status. The public artifact
`phase141-live-acceptance-<run ID>` contains `report.json` and
`runtime-provenance.json`. It excludes raw Issue/source/test text, tokens and
the private Ledger/stores. Those stores are local to the temporary runner;
the public summary is not a recovery backup. The adapter does not claim global
exactly-once behavior across manually deleted/recreated launch branches.
Recreating a consumed launch branch is not an admitted retry.

### Actual run evidence

#### 2026-12-07 — new publication, preserved original failure and separate observation

The unchanged [original writer report](evidence/phase1-4-1-live-acceptance-2026-12-07.json)
has SHA-256
`a070e5cdbf50ac2b7498bec8cb7e0f5038f5b4e65ac38989afefdb33dbc43b7e`.
Its [Actions artifact](https://github.com/volcano-code/AetherOS/actions/runs/47756967424/artifacts/16032641457)
also retains the runtime provenance. The
[separate read-only report](evidence/phase1-4-1-observation-2026-12-07.json)
has SHA-256
`092a45aa0f551db0645d095f44cea745a736c4bcb6a1f985b16a3bc5229d157c`
and its own [Actions artifact](https://github.com/volcano-code/AetherOS/actions/runs/47758799616/artifacts/16033481224).

| Evidence | Recorded value |
| --- | --- |
| New owner-reviewed attempt | Manifest UUID `abaa12c9-d08b-4837-a740-071b5cf11475`; digest `23c3c12ffbd582c0c676fa0289f2e9fc78d2d38b947ed3e8404b4736a0b48e6e`; [writer run 47756967424](https://github.com/volcano-code/AetherOS/actions/runs/47756967424), attempt 1. |
| Source, launch and baseline | Fresh read of [Issue #13](https://github.com/volcano-code/AetherOS/issues/13), numeric ID `6808315308`, retained snapshot digest `a9cc7df02a8023ab0f67a443fa740275f5ad11dad6acca0919f150128cb18632`; launch `7ebcc08d82628ca769ebf5e07ec41ac6550ba0ad`; baseline `2c1cd55d17269f8a22b340e037ef7b5da0520d55`. |
| Actual Hermes and Docker | The eight-test baseline reproduced the defect, exit 1; pinned Hermes completed the reviewed schema replacement; the same eight tests passed, exit 0. Both container terminations/removals confirmed. |
| Production writes and journal | 77 HTTP requests: 72 GETs and five POSTs; POST statuses `201, 201, 201, 201, 201`; zero automatic retries; ten journal events ending at `pull_request/after`. |
| Product identity | [Draft PR #15](https://github.com/volcano-code/AetherOS/pull/15); delivery run `08887a79-3418-48bb-aac9-f10dbd00f6e9`; branch `aetheros/pr-08887a79-3418-48bb-aac9-f10dbd00f6e9`; commit `6ebd520b5ecb24df5a47f51997a816d2a8fabd0f`; tree `9ce626d06083237dfc4dd11cf6756a741cac5d4a`. |
| Original settlement and acceptance | Product delivery `published`, Effect Kernel `succeeded`, publication reason `verified_draft`. The later observer returned `unknown`; overall acceptance remains `failed`, and saved delivery remains `published`. |
| Separate corrected observation | [Run 47758799616](https://github.com/volcano-code/AetherOS/actions/runs/47758799616), attempt 1 at `91b240bbe2b2d8e007e59383dcabdea55fab6c50`, passed: 23 GETs all 200, zero writes, zero blocked requests, PR #15 `matched`. No private Ledger access or historical settlement update. |
| Independent remote content | Fetching the real baseline and product Git objects showed only `aetheros/harness/schema.py` changed: three insertions and one deletion, with replacement SHA-256 `1a1d67d52622d45ddd2708b6ffc38218a008e8c60b72e96be659afbc1eebccf4`. |

The observer defect was confirmed against actual GitHub list and detail
responses: the list item omitted `maintainer_can_modify`, while PR #15's detail
matched the approved properties. The fix uses a validated candidate number and
canonical URL to request the fixed-repository detail, then retains complete
validation of draft/open/unmerged state, maintainer access, title/body and
head/base identities. The fixture now returns realistic list summaries; four
new contracts cover this compatibility boundary and reject identity/detail
substitution.

The read-only probe rebuilt plan digest
`37abbc6d0af234b308a68498540403101ef949017da509f52c076be4c3290458`
exactly from the pinned original report, reviewed manifest and provider reads.
Its workflow grants only Contents/Pull requests read permissions, and its
transport rejects non-GET methods and payloads before delegation. It did not
invoke publication or obtain another delivery permit. The two original writer
reports remain unchanged; this matched observation is separate new evidence.

#### Historical 2026-12-05 — partial publication remains UNKNOWN

The [complete sanitized original report](evidence/phase1-4-1-live-acceptance.json)
is preserved with SHA-256
`ee1c55b50acb8023ff231428f5c8e1613d0c9207ea9e9a6812e9224726418502`.
The [original Actions artifact](https://github.com/volcano-code/AetherOS/actions/runs/47495055861/artifacts/15921799585)
also contains the runtime provenance. Neither contains a successful PR receipt.

| Evidence | Recorded value |
| --- | --- |
| Historical live writer acceptance status | **UNKNOWN after PR HTTP 403. This attempt did not validate successful live PR creation.** |
| Acceptance manifest ID and digest | ID `afbe9911-629e-41c3-a3c7-285b5754f399`; digest `696a525b80613101041f24dc386a301146f27ae6121f324019636fc25514b877`. |
| Selected Issue snapshot | [Issue #13](https://github.com/volcano-code/AetherOS/issues/13), numeric ID `6808315308`; digest `a9cc7df02a8023ab0f67a443fa740275f5ad11dad6acca0919f150128cb18632`. |
| Implementation and Actions run | Implementation `5439f2c689f597cae3312d503cf6855963840560`; [run 47495055861](https://github.com/volcano-code/AetherOS/actions/runs/47495055861), attempt 1. |
| Launch commit | `c2babd44a11337aee58618f5a757036f8fcfd47c` on `acceptance/phase141-live-afbe9911-629e-41c3-a3c7-285b5754f399`. |
| Prepared baseline | `f19689b9eab43b25a08a5d26752c3e070ac84cb8` on `acceptance/phase141-baseline-afbe9911-629e-41c3-a3c7-285b5754f399`; historical schema plus eight regressions. |
| Baseline Docker result | Eight-test suite reproduced the expected bug, exit 1; snapshot `84ea834496d770e4a904c68558cdc75e9284969b1d815cfe08d5096efc38c3ad`; termination and cleanup confirmed. |
| Real Hermes edit | Completed through pinned worker `f7e2898aaefc8f967dbf7345e3999a65672fe60e`; effect `4e864684-f489-4235-960d-dcfe2a3b8c22`. |
| Post-edit Docker result | Same eight tests passed, exit 0; evidence `e9c7a9669abf7c4cf37c67277bcf98b279fd4f842eb66df98639adfcfc21dfbd`; termination and cleanup confirmed. |
| HTTP operations | 72 total: 67 GET and five POST attempts, with POST statuses `201, 201, 201, 201, 403`; automatic retries 0. |
| Product delivery run and branch | `93eaec40-407a-4ec9-b6f1-ee1b119bb6dd`; `aetheros/pr-93eaec40-407a-4ec9-b6f1-ee1b119bb6dd`. |
| Product commit and tree | Commit `8739abe2697598fcdc1ffab2419b3314ae6271d0`; tree `8fb25346f00e51c61bc1d3613d33ddd9e1ac4d63`. |
| Journal and local settlement | Nine progress events, last `pull_request/before`; effect/workflow `unknown`; result evidence `7e5dbd6a6c9c9f087a0e27d7c6388dc483f736ec157d4cfcc81145ecc66a6c3d`. |
| Later observation and PR identity | Read-only observation `diverged`; matching PR query empty; `pr_number`/`pr_url` null; original UNKNOWN retained. |

The two actual Docker container identities are preserved in the report:
baseline `c652af0f51d8d0bfa09816fd5583ef19e907fb87cb3cf95c7139f7b8e487de26`
and post-edit `88d373110f5079576b5052dbd07f5172a0d7d64a3622a5b7ba31a0f931dfb963`.
Both have `termination_confirmed=true` and `cleanup_confirmed=true`.
Independent remote ref/commit reads matched the created branch to the reported
commit and tree. Fetching that branch and the baseline showed only
`aetheros/harness/schema.py` changed: three insertions and one deletion, with
replacement SHA-256
`1a1d67d52622d45ddd2708b6ffc38218a008e8c60b72e96be659afbc1eebccf4`.

The nine journal records comprise four confirmed before/after pairs and the
last PR `before` marker. The missing success marker and complete PR receipt
prevent a successful publication settlement. The empty later PR query is an
observation at that time; it does not change UNKNOWN or authorize replay.

### Attempt isolation and remaining boundary

The 2026-12-07 writer used its own reviewed manifest, UUID, launch branch and
independent capability/edit/test/delivery approvals after owner permission
confirmation. It did not replay the 2026-12-05 UNKNOWN attempt. The subsequent
read-only probe observed the already published PR; it did not rerun either
writer, access private runner history or change settlement.

Do not rerun an old Actions attempt, recreate a consumed launch branch, reuse
a delivery permit, or automatically change settings/credentials or repair or
delete partial objects. Any further write attempt requires a new independently
reviewed action. The [development PR #14](https://github.com/volcano-code/AetherOS/pull/14)
and product [PR #15](https://github.com/volcano-code/AetherOS/pull/15) are both
open drafts and unmerged. The development PR is a separate code-review artifact;
it is not evidence that the product connector created a PR.

## Verification and remaining work

The original local implementation gate completed **566 tests in 20.717 seconds** with
Ruff and `git diff --check` passing. Separately, the actual pinned Hermes
registry probe passed **12 checks** and its actual workspace worker probe
passed **11 checks** locally. The subsequent actual cloud evidence is:

| Gate | [Push 47494865356](https://github.com/volcano-code/AetherOS/actions/runs/47494865356) | [PR 47494891956](https://github.com/volcano-code/AetherOS/actions/runs/47494891956) |
| --- | --- | --- |
| Overall | 8/8 jobs success, attempt 1 | 8/8 jobs success, attempt 1 |
| Python 3.12 contracts | 566 tests, 20.767 seconds, OK | 566 tests, 19.057 seconds, OK |
| Python 3.13 contracts | 566 tests, 21.300 seconds, OK | 566 tests, 13.413 seconds, OK |
| Actual Hermes registry/workspace/recovery/leases | 12 / 11 / 9 / 12 checks passed | 12 / 11 / 9 / 12 checks passed |
| Actual Docker containment/failure/limits/workflow | Five scenarios, 24 checks; cleanup confirmed | Five scenarios, 24 checks; cleanup confirmed |
| Issue delivery using simulated GitHub | 20 checks; stale-source zero-write rejection | 20 checks; stale-source zero-write rejection |
| Actual read-only HTTPS | Five checks, nine GETs, zero writes | Five checks, nine GETs, zero writes |

Both runs report implementation head
`5439f2c689f597cae3312d503cf6855963840560`. The PR run's checkout was the
synthetic test merge `5a6c77d5ebe3833b040cf047bd42d1cd4e18a1a6`. Its HTTPS
probe read the event's base SHA `7079d3f…`, while the push probe read `5439f2c…`.
These original CI results do not override either writer's recorded outcome.
The 2026-12-05 attempt remains UNKNOWN; the 2026-12-07 writer retains overall
`failed`, delivery `published`, effect `succeeded` and observation `unknown`.

The observer fix `91b240bbe2b2d8e007e59383dcabdea55fab6c50` passed **570 local
contracts**, Ruff, compilation and `git diff --check`. Its
[push CI 47758739431](https://github.com/volcano-code/AetherOS/actions/runs/47758739431)
and [PR CI 47758746178](https://github.com/volcano-code/AetherOS/actions/runs/47758746178)
both completed attempt 1 with **8/8 jobs successful**, including 570 contracts
on each Python 3.12/3.13 interpreter. The verified probe counts remained Hermes
12/11/9/12, Docker 24, Issue delivery 20 and HTTPS five checks/nine GETs/zero
writes. The PR checkout was synthetic merge
`a7d85f22b28181903dbbc7095d4f8b3bee31df5f`; its HTTPS probe read base `7079d3f…`,
while the push probe read `91b240b…`.

Product PR #15 has separate
[Cloud CI 47757130710](https://github.com/volcano-code/AetherOS/actions/runs/47757130710)
evidence: all eight jobs succeeded on attempt 2, including 566 Python 3.12
contracts in 16.265 seconds. That suite tested product commit
`6ebd520b5ecb24df5a47f51997a816d2a8fabd0f`, before the observer fix. The dedicated
read-only follow-up passed independently with the exact matched plan and zero
writes, as recorded above. None of these later results turns an original
failed or UNKNOWN report into a passed writer run.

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
Hermes/Docker execution. The fresh writer plus the independent read-only
follow-up verifies the real Issue-to-reviewed-edit-to-tested-draft-PR path,
while preserving the historical partial effect and original observation
failure. These host-prepared scenarios are not a general autonomous coding
benchmark and do not implement model planning or an authenticated approval UI.

The subsequent [Phase 1.5 approval workbench](PHASE_1_5_AUTHENTICATED_APPROVALS.md)
adds scoped owner authentication, complete review UI and atomic authenticated
decision receipts. It does not retroactively authenticate this phase's historical
host receipts or change its live acceptance reports. Remaining product work
includes authenticated task intake, durable capability admission, admitted
model-generated proposals, broader Hermes dispatch coverage, realistic task
evaluation, provider credential management, encrypted artifact lifecycle and
operational handling of partial remote effects. Model-visible tools remain
disabled until their admission gates pass. Updates to existing PRs, merges and
cleanup require separate explicit contracts.

## Implementation references

- [Issue client and snapshot](../aetheros/integrations/github/issues.py)
- [Atomic Issue task service](../aetheros/tasks/github_issue.py)
- [Versioned delivery service](../aetheros/tasks/github_delivery.py)
- [Issue contracts](../tests/test_github_issue.py)
- [Harness regression contracts](../tests/test_harness_policy_keys.py)
- [Standard integration and HTTPS probes](../scripts/aetheros_github_delivery_probe.py)
- [Exact-plan read-only follow-up](../scripts/aetheros_github_observation_probe.py) and [its workflow](../.github/workflows/github-observation.yml)
- [Security invariants](../SECURITY.md)
- [Technology coverage](TECHNOLOGY_COVERAGE.md)
