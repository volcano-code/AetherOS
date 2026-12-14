# CI artifacts

The cloud CI workflow retains the following artifacts per workflow run:

- **Python package** — wheel and source distribution from the build job.
- **Runtime dependency manifest** — declared base and optional project dependencies extracted from `pyproject.toml`, including the pinned `web` server extra.
- **Environment SBOM** — CycloneDX inventory of the isolated compliance job environment.
- **License inventory** — package/license/URL inventory for the compliance job environment.
- **Dependency audit** — pip-audit report for the compliance job environment.
- **Pinned registry compatibility** — `hermes-registry-python-3.14` contains the
  real upstream registry probe's JSON checks, exact Hermes SHA, interpreter
  version and synthetic handler count. It does not represent the full Hermes
  upstream suite or a live provider run. Its minimal YAML dependency is in the
  dedicated probe environment, separate from the compliance environment SBOM.
- **Workspace task compatibility** — the same compatibility artifact also
  contains `workspace-worker.json`: host-reviewed tasks, real file writes
  through child workers, revision conflicts and discarded-acknowledgement
  uncertainty. It explicitly reports no LLM-generated proposal or provider call.

- **Fresh-process workspace recovery** — `workspace-recovery.json` records distinct producer/consumer host processes, unchanged review identity, independently supplied host admission, an approved real-worker write with one dispatch, and a restored denial with zero dispatches. It covers pending reviews only, not lease-based recovery of in-flight workers.

- **Worker ownership and fencing** — `workspace-leases.json` adds real pinned-Hermes heartbeat renewal beyond the original lease deadline, a fresh-process lost-ack recovery that retains UNKNOWN until explicit evidence, and a revoked-token worker rejection. The fault fixture omits the parent early-cancellation callback only to independently exercise the child write guard; production callbacks remain required by WorkspaceTaskService. No provider/model call or OS-sandbox claim is made.

- **Durable capability admission** — `capability-admission.json` in the same
  `hermes-registry-python-3.14` artifact records independent producer, consumer
  and revoker processes. It verifies original pin/action and authenticated
  decision recovery without new grants, one real pinned-Hermes workspace edit,
  and rejection of revoked, regranted or unpinned-session authority without
  worker invocation. Permission text, source content, tokens and private Ledger
  files are excluded. The probe requires actual Hermes and has no skip-to-pass
  path. Its credential/Inbox calls are in process, not a new HTTP capability
  administration boundary; no model, Docker or provider call is claimed by this
  report. It adds a step to the existing runtime job, not another CI job.

- **Isolated tests** — the **isolated-tests-docker** artifact contains
  **runtime-provenance.json** and **test-execution.json**. The new Linux Docker
  job records the resolved official base RepoDigest, resulting immutable image
  ID, host/container Python versions and containment checks. Five real
  scenarios cover independent read-only inputs, network/host access
  restrictions, assertion failure, timeout, combined-output limit, and a
  reviewed Hermes edit followed by separately approved tests and fresh-process
  evidence readback. Docker is required; this gate cannot pass by skipping
  execution. The test image has its own packages, which are not included in the
  separate host compliance SBOM. Runtime image SBOM/vulnerability policy remains
  deployment work.

- **Offline release checks** — each contracts job saves `release.json` under
  `offline-release-python-<version>`. This report contains the source commit,
  Hermes gitlink, individual results for 22 named regressions and a replay of
  the published development batch. It omits test diagnostics and requires a
  clean checkout. Downloading an artifact does not imply its checks passed.
- **Retrieval split v2** — `retrieval-split.json` covers the 12 public families,
  both questions per family, evidence budgets and the [frozen commitment](../evals/retrieval/v2/holdout.lock.json).
  CI runs only `check`. Its `holdout_verified` is false and `scores` is null.
  Only the isolated local host can validate private file contents.
- **Local vector replay** — `paired-retrieval.json` summarizes the five public
  development strategies [measured offline](evidence/r2-03/README.md).
  CI recomputes rankings, scores and timing percentiles from the frozen record.
  The recorded local CPU timings belong to the original experiment.
- **Ablation and paired decision** — `retrieval-decision.json` records the
  [two-arm aggregate](evidence/r2-04/aggregate.json) after recomputing the
  seven public arms and checking the frozen selection and adoption conditions.
  CI has no private input. It cannot reconstruct the held-out rankings.
- **Retrieval baseline** — the same contracts artifact includes `retrieval.json`.
  It contains 40 public context comparisons scored without a model, Docker or MCP.
  [Hermes stdio verification](PHASE_1_10_RETRIEVAL_MCP.md) remains a separate
  local exercise with an approved base image and cached dependencies.
- **Offline evaluation** — verify the public manifest and commitment in the contracts matrix.
  The Docker job saves `development-oracle.json` (88 behavior checks),
  `repair.json` (the original three delivery scenarios) and `development-batch.json`
  (ten paired public tasks). Recompute its summary with `scripts/aetheros_eval_batch.py replay`.
  CI has no private fixtures, model credentials or held-out agent scores.

- **Offline task workbench** — the Docker job also runs the [browser probe](../scripts/aetheros_workbench_probe.py).
  `workbench.json` and `workbench-ui/*.png` cover three synthetic Issues,
  a separate cancellation and denial, server/worker restart, and independent
  reads of two local Git drafts. The probe records screenshot hashes, browser
  version, development evidence, commit identities and the two pseudonymous JSON exports verified in the browser. It writes no user
  credentials or private state to the artifact. The approval-only Chromium job
  still tests the earlier standalone application.

- **Governed delivery fixture** — `github-delivery.json` in the Docker artifact
  has **23 checks** in CI's `--authenticated-approvals` mode, covering read-only Issue #13 intake and atomic task binding,
  the real pinned-Hermes worker, real isolated Docker tests, separate delivery
  approval and a simulated GitHub peer backed by independent Git objects. It
  records exact source/Issue/test/plan/effect identities, five create operations
  and ten progress events for a confirmed attempt, immutable result readback
  and replay rejection. A second separately approved attempt loses its final
  response; read-only observation finds its PR while its status stays UNKNOWN.
  A third prepared attempt sees a changed Issue and is rejected before claim
  with **zero additional mutations**. The original Issue body stays out of
  Ledger/PR metadata, and another fresh process reads its binding and delivery
  results with **zero HTTP requests** and no usable Docker executable. The
  peer's two draft PRs, ten writes and URLs are fixtures, not live provider writes.
  Three additional checks verify that the edit, test and delivery decisions go
  through the real credential/inbox boundary, create authenticated receipts,
  leave all execution counters unchanged, and are consumed by the original
  production services. The delivery consumer also verifies the receipt from a
  fresh process. These are in-process authenticated decisions;
  `http_approval_exercised=false` explicitly separates them from browser evidence.

- **Authenticated approval console** — the ninth CI job runs the production
  ASGI application in an independent Uvicorn process and drives it with real
  Playwright/Chromium. Its `authenticated-approval-console` artifact contains
  `approval-browser.json` and `approval-console.png`, retained for 14 days.
  Synthetic owner-isolated reviews exercise complete text rendering, login,
  approval, denial, logout, independent process restart and durable readback.
  The probe rejects a missing browser, checks token absence from the Ledger and
  report, and verifies unchanged workspace content and zero execution calls.
  The screenshot contains only synthetic review content. Neither private token
  files nor the review database are uploaded. Local `--http-only` smoke is
  explicitly reported as such and cannot satisfy this browser gate.

- **Read-only GitHub interoperability** — a separate `github-read-only` artifact
  records production HTTPS transport reads of the current repository and base,
  exact file/tree checks, selected Issue #13 and plan construction with **zero
  mutations**. Its **five checks** normally issue **nine GET requests**. The
  Issue number, numeric ID, URL, state and snapshot digest are reported; its
  title/body are not. Closed Issues remain readable in this interoperability
  job; intake/delivery separately require an unchanged open source. The job has
  `contents: read` and `issues: read`; its explicit ephemeral token is not part
  of the artifact. A passing read-only probe is not a live write test. The
  assistant's separate development PR is also not product connector evidence.

These counts describe the required probe implementations. Each cloud result
must be checked against the report uploaded by that exact workflow run. Local
validation that substitutes `ControlledBackend` or `FileClient` establishes
probe wiring only; it cannot stand in for real Hermes/Docker or HTTPS evidence.

### Verified Phase 1.6 durable admission

Implementation `e8ba61301eb7c015c77a0ab58acf0657bcf74b07` passed
[push run 48006968830](https://github.com/volcano-code/AetherOS/actions/runs/48006968830)
and [PR run 48007043679](https://github.com/volcano-code/AetherOS/actions/runs/48007043679),
both **9/9 jobs on attempt 1**. Python 3.12/3.13 each passed 697 contracts.
The new real-Hermes capability report passed 17 checks with one worker invocation
and zero consumer authority mutations. Existing Hermes checks passed 12/11/9/12,
Chromium 13, Docker 24, authenticated delivery 23 and HTTPS five checks/nine
GETs/zero writes. Quality, packaging and compliance passed as well.

Four downloaded PR artifacts were verified against GitHub's advertised ZIP
SHA-256 values:

| Artifact | Identity | Verified ZIP SHA-256 |
| --- | --- | --- |
| Pinned Hermes, including durable admission | 16143562389 | `c8835f1728305fe341467952f28aa77ad86cd6ed656f0b7b8326bd1c44a36513` |
| Authenticated Chromium | 16143981155 | `725878c8003baa4aaa6396240013a8f84c82853b0dea1b33967b958923d9aa02` |
| Isolated tests and authenticated delivery | 16144365957 | `720498befca651cb6db9b1d7aca65ebb7dfeb2c1a40f17d198152ea9574d4d9b` |
| Read-only HTTPS | 16143831365 | `1c3720fafbc4d24681b2027c2340f344dfb3e655b480d611b47f6ed09b276b4f` |

The [evidence index](evidence/phase1-6-ci-evidence-2026-12-08.json) records exact
workflow/job/report identities and six unchanged preserved JSON reports. The
complete [new capability report](evidence/phase1-6-capability-admission-2026-12-08.json)
distinguishes trusted-host capability decisions from in-process authenticated
action decisions. Browser evidence remains separate; the delivery peer is
explicitly simulated, and the HTTPS report performs reads only. See
[Phase 1.6 verification](PHASE_1_6_DURABLE_CAPABILITY_ADMISSION.md#verified-cloud-implementation).

### Verified Phase 1.5 authenticated approvals

Implementation `6141deb7a923465dd340b1a0dda632876978c543` passed both
[push run 47782146025](https://github.com/volcano-code/AetherOS/actions/runs/47782146025)
and [PR run 47782197694](https://github.com/volcano-code/AetherOS/actions/runs/47782197694),
each on attempt 1 with **9/9 jobs successful**. Python 3.12/3.13 each passed
629 contracts. The new browser job passed 13 checks; the authenticated
Hermes/Docker delivery probe passed 23 checks. Existing Docker containment
passed 24 checks, Hermes probes passed 12/11/9/12, and production read-only
HTTPS passed five checks/nine GETs/zero writes. Quality, package and compliance
also passed, with no known vulnerability reported in the audited host Python
environment.

The downloaded PR artifacts were independently checked against their GitHub
SHA-256 digests:

| Artifact | GitHub identity and ZIP SHA-256 |
| --- | --- |
| Authenticated approval console | [16043655527](https://github.com/volcano-code/AetherOS/actions/runs/47782197694/artifacts/16043655527); `4b845f03e46cda472f217ede335dcdd91ac07c7d182d623d525fcd6f585b7799` |
| Isolated tests and delivery | [16043272465](https://github.com/volcano-code/AetherOS/actions/runs/47782197694/artifacts/16043272465); `455888b07ee734057ad0b9569b5154743f083aefa947c5000ae47c7b2910362e` |
| Pinned Hermes | [16042427099](https://github.com/volcano-code/AetherOS/actions/runs/47782197694/artifacts/16042427099); `adcf5577a66b0011c493becf27f278c70bfeea7201e0d0ea083f2a44f55329c9` |

Preserved reports and the browser/in-process/live-provider scope distinctions
are in [Phase 1.5 verification](PHASE_1_5_AUTHENTICATED_APPROVALS.md#verification).
The initial screenshot belongs to this exact run. UI follow-up `445fd2d` passed
[push 47784203751](https://github.com/volcano-code/AetherOS/actions/runs/47784203751)
and [PR 47784215164](https://github.com/volcano-code/AetherOS/actions/runs/47784215164),
both 9/9 jobs on attempt 1, with the same 629 contracts per Python interpreter,
13 browser, 23 authenticated-delivery and 24 Docker checks. Its new
[approval artifact 16042384740](https://github.com/volcano-code/AetherOS/actions/runs/47784215164/artifacts/16042384740)
has ZIP SHA-256
`766a46c2a66ef73a836f5a5bfe0bdb97893f6ee0aaafec08e53bc172db611475`.
The [browser report](evidence/phase1-5-browser-reviewed-ui-2026-12-07.json),
[actual screenshot](evidence/phase1-5-approval-console-2026-12-07.png) and
[file-digest index](evidence/phase1-5-ci-evidence-2026-12-07.json) are retained in
the repository; none replaces the earlier report.

### Verified Phase 1.4.1 standard CI

Implementation `5439f2c689f597cae3312d503cf6855963840560` passed both
[push run 47494865356](https://github.com/volcano-code/AetherOS/actions/runs/47494865356)
and [PR run 47494891956](https://github.com/volcano-code/AetherOS/actions/runs/47494891956),
each on attempt 1 with **8/8 jobs successful** and five artifacts uploaded.
Their job logs independently report the same required results:

| Gate | Verified in each run |
| --- | --- |
| Python 3.12 and 3.13 contracts | 566 tests on each interpreter, all passing. |
| Actual pinned Hermes | Registry 12, workspace 11, fresh-process recovery 9, lease/fencing 12 checks. |
| Actual Docker | Five scenarios and 24 checks; all five container terminations/removals confirmed. |
| Issue-linked delivery | 20 checks; ten simulated POSTs across two attempts, stale-Issue attempt zero additional writes, historical read zero HTTP. |
| Actual GitHub HTTPS | Five checks, nine GETs, zero writes; Issue #13 identity and digest validated. |
| Quality, package and compliance | All successful. |

The PR run tested GitHub's merge checkout; its HTTPS probe deliberately read
the event's base SHA `7079d3f…`. The push HTTPS probe read `5439f2c…`. Neither
read-only report establishes a provider write.

### Verified PR-observer compatibility fix

The fix `91b240bbe2b2d8e007e59383dcabdea55fab6c50` passed
[push run 47758739431](https://github.com/volcano-code/AetherOS/actions/runs/47758739431)
and [PR run 47758746178](https://github.com/volcano-code/AetherOS/actions/runs/47758746178),
both on attempt 1 with **8/8 jobs successful**. Each Python 3.12/3.13 job passed
**570 contracts**. Both runs also verified Hermes 12/11/9/12 checks, Docker's
24 containment checks, Issue delivery's 20 checks and HTTPS's five checks/nine
GETs/zero writes. The new four contracts cover PR-list/detail compatibility,
invalid candidate identities, detail drift and candidate substitution.

The PR checkout was the synthetic merge
`a7d85f22b28181903dbbc7095d4f8b3bee31df5f`; its HTTPS probe still read the event's
base `7079d3f…`. The push probe read `91b240b…`. These standard-CI runs remain
separate from the live writer and the dedicated read-only observation below.
Product PR #15 also passed its own [Cloud CI 47757130710](https://github.com/volcano-code/AetherOS/actions/runs/47757130710)
on attempt 2 with all eight jobs successful; its Python 3.12 job passed 566
contracts against the product change, before the observer fix.

## Separate one-shot live acceptance artifact

[`github-live-acceptance.yml`](../.github/workflows/github-live-acceptance.yml)
defines **One-shot live GitHub acceptance** separately from standard CI. Its
artifact is `phase141-live-acceptance-<Actions run ID>` and contains:

| File | Evidence |
| --- | --- |
| `report.json` | Manifest/event identity, fixed owner/repository/Issue identity, phase/status, baseline and passing-test container/result digests, action/review/plan digests, expected and observed Git identities, mutation-journal head/count, sanitized HTTP method/stage/status and read-only observation. |
| `runtime-provenance.json` | Resolved base image digest, built image ID, architecture/OS and recipe digest. A sampled base tag is not a cross-run durable image-admission policy. |

The adapter accepts only a newly created owner-pushed
`acceptance/phase141-live-<UUID>` branch, exact manifest and first Actions
attempt. The baseline preserves the affected Harness source from `7079d3f`
and adds eight regression tests. Actual Docker must reproduce that bug before
the pinned Hermes worker applies the manifest's one-file replacement; a
separate approved test execution must then pass the same eight tests before
delivery can be prepared. The product PR may change only
`aetheros/harness/schema.py` relative to that prepared baseline.

This historical live adapter's capability, edit, test and delivery decisions are trusted-host receipts derived
from the owner-reviewed manifest. No model is called, and there is no claim of
authenticated end-user approval UI. Standard CI still has no writer token;
the live job explicitly requests Contents/Pull requests write and Issues read.
GitHub may nevertheless reject PR creation under its repository Actions
settings. The adapter does not change those settings, broaden credentials,
retry or delete partial remote objects. A created branch can remain after a
rejected PR request, and later observations do not rewrite UNKNOWN.

The report excludes Issue/source/replacement text, raw test output, credentials
and the private Ledger/artifacts. Private data remain temporary runner files;
the public artifact is a bounded status/digest record, not a complete recovery
backup. Upload is attempted even after failure. Recreating a consumed launch
branch is not an admitted retry and is outside any global exactly-once claim.

### 2026-12-07 live publication and original failed acceptance

After owner confirmation of Actions PR-creation permission,
[run 47756967424](https://github.com/volcano-code/AetherOS/actions/runs/47756967424)
used a new owner-reviewed manifest/UUID and independent baseline, launch branch
and approvals. It created [draft PR #15](https://github.com/volcano-code/AetherOS/pull/15),
but the subsequent read-only observer rejected a PR-list item missing the
detail-only `maintainer_can_modify` field. The original overall `failed` result
is preserved alongside delivery `published`, effect `succeeded` and observation
`unknown`; these are different layers of evidence.

The [original Actions artifact 16032641457](https://github.com/volcano-code/AetherOS/actions/runs/47756967424/artifacts/16032641457)
contains the live report and runtime provenance. The unchanged full report is
[phase1-4-1-live-acceptance-2026-12-07.json](evidence/phase1-4-1-live-acceptance-2026-12-07.json),
with SHA-256
`a070e5cdbf50ac2b7498bec8cb7e0f5038f5b4e65ac38989afefdb33dbc43b7e`.

| Evidence | Actual observation |
| --- | --- |
| New reviewed attempt | Manifest UUID `abaa12c9-d08b-4837-a740-071b5cf11475`; launch `7ebcc08d82628ca769ebf5e07ec41ac6550ba0ad`; baseline `2c1cd55d17269f8a22b340e037ef7b5da0520d55`. |
| Real execution | Historical defect reproduced in Docker; pinned Hermes edit completed; the same eight regressions passed in Docker. Both container terminations/removals confirmed. |
| Provider traffic and journal | 77 requests: 72 GETs and five POSTs, all POSTs 201; zero automatic retries; ten journal events ending at `pull_request/after`. |
| Product publication | Draft PR #15; delivery run `08887a79-3418-48bb-aac9-f10dbd00f6e9`; commit `6ebd520b5ecb24df5a47f51997a816d2a8fabd0f`; delivery `published`, effect `succeeded`. |
| Original acceptance outcome | Overall `failed`; subsequent observation `unknown`; saved delivery remains `published`. The original report was not amended. |
| Independent content readback | Real Git objects differ from the approved baseline only in `aetheros/harness/schema.py`, three insertions and one deletion, with the reviewed replacement digest. |

### Separate read-only observation artifact

The corrected observer fetches full PR detail before validating every approved
property. [`github-observation.yml`](../.github/workflows/github-observation.yml)
runs [`aetheros_github_observation_probe.py`](../scripts/aetheros_github_observation_probe.py)
with only Contents/Pull requests read permissions. Its transport rejects
non-GET methods and request payloads before delegation. It pins the unchanged
original report and reviewed manifest, reconstructs the original plan, and
requires the exact original plan/object identities before observing PR #15.

[Run 47758799616](https://github.com/volcano-code/AetherOS/actions/runs/47758799616)
passed on attempt 1 at `91b240b`: **23 GETs, all 200; zero writes; zero blocked
requests; observation `matched`**. The artifact
[`phase141-read-only-observation-47758799616`](https://github.com/volcano-code/AetherOS/actions/runs/47758799616/artifacts/16033481224)
contains its `report.json`. The preserved
[phase1-4-1-observation-2026-12-07.json](evidence/phase1-4-1-observation-2026-12-07.json)
has SHA-256
`092a45aa0f551db0645d095f44cea745a736c4bcb6a1f985b16a3bc5229d157c`.
The plan digest is
`37abbc6d0af234b308a68498540403101ef949017da509f52c076be4c3290458`.
No private Ledger was accessed and no historical settlement was updated.
This is a separate observation of the existing publication, not another writer
attempt or a replacement for the original failed acceptance report.

### Historical 2026-12-05 partial attempt

[Run 47495055861](https://github.com/volcano-code/AetherOS/actions/runs/47495055861)
reached actual PR creation, which returned **HTTP 403**. This historical
acceptance and product effect remain **UNKNOWN**; that attempt did not validate
successful live PR creation.
The [original Actions artifact 15921799585](https://github.com/volcano-code/AetherOS/actions/runs/47495055861/artifacts/15921799585)
contains the report and runtime provenance. The full sanitized report is also
preserved as [phase1-4-1-live-acceptance.json](evidence/phase1-4-1-live-acceptance.json),
with file SHA-256
`ee1c55b50acb8023ff231428f5c8e1613d0c9207ea9e9a6812e9224726418502`.

| Evidence | Actual observation |
| --- | --- |
| Launch and baseline | Launch `c2babd44a11337aee58618f5a757036f8fcfd47c`; baseline `f19689b9eab43b25a08a5d26752c3e070ac84cb8`. |
| Real bug reproduction and fix | The eight-test suite failed on the historical defect in Docker; the real Hermes edit completed; the same eight tests passed in Docker. Both containers were confirmed terminated and removed. |
| Provider traffic | 72 requests: 67 GET and five POST attempts. Blob/tree/commit/branch returned 201; PR returned 403. No automatic write retry. |
| Product delivery | Run `93eaec40-407a-4ec9-b6f1-ee1b119bb6dd`; branch `aetheros/pr-93eaec40-407a-4ec9-b6f1-ee1b119bb6dd`; commit `8739abe2697598fcdc1ffab2419b3314ae6271d0`. |
| Journal and outcome | Nine progress events, ending at `pull_request/before`; effect and workflow UNKNOWN; later read-only observation `diverged`, matching PR query empty. |
| Independent remote readback | Ref/commit identities matched the report; the branch differs from the prepared baseline only in `aetheros/harness/schema.py` (three insertions, one deletion), with the reviewed replacement digest. |

The job logged effective Contents/Pull requests write and Issues read scopes.
An additional repository/organization permission policy is a suspected reason
for the 403; its actual setting value was not read by this run. No settings,
credentials or partial remote objects were automatically changed. The owner
later confirmed permission before the independent 2026-12-07 manifest/UUID and
approvals. This old run and its partial branch were not rerun, repaired or
deleted. See [Phase 1.4.1](PHASE_1_4_1_ISSUE_LINKED_DELIVERY.md#actual-run-evidence)
for the separate original outcomes, provider identities and observation.

## Compliance scope

The compliance environment intentionally includes its audit/reporting tools. Therefore its environment SBOM and license inventory describe the complete CI compliance environment, not only AetherOS runtime dependencies. The runtime dependency manifest separately identifies the dependencies declared by AetherOS.

The compliance job installs `.[web]` so the server extra is included in the
environment audit and license inventory. Playwright, its downloaded browser and
the separate Docker image have their own CI environments; this host SBOM does not
claim to inventory those environments. Declared runtime dependencies must be
reflected in `pyproject.toml` and reviewed in the dependency audit. A green scan
is a point-in-time result, not a permanent guarantee.
