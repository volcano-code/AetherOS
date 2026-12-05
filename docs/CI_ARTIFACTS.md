# CI artifacts

The cloud CI workflow retains the following artifacts per workflow run:

- **Python package** — wheel and source distribution from the build job.
- **Runtime dependency manifest** — declared project dependencies extracted from \`pyproject.toml\`.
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

- **Governed delivery fixture** — `github-delivery.json` in the Docker artifact
  has **20 checks** covering read-only Issue #13 intake and atomic task binding,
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

Capability, edit, test and delivery decisions are trusted-host receipts derived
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

### Recorded live partial attempt

[Run 47495055861](https://github.com/volcano-code/AetherOS/actions/runs/47495055861)
reached actual PR creation, which returned **HTTP 403**. The acceptance and
product effect remain **UNKNOWN**; successful live PR creation is not validated.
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
for the 403; its actual setting value was not read. No settings, credentials or
remote objects were automatically changed. A repository owner should inspect
the relevant permission before authorizing a fresh manifest/UUID and separate
approvals for any further attempt. The old run is not rerun or repaired.
See [Phase 1.4.1](PHASE_1_4_1_ISSUE_LINKED_DELIVERY.md#actual-run-evidence) for
the complete source binding, provider identities and next-step boundary.

## Compliance scope

The compliance environment intentionally includes its audit/reporting tools. Therefore its environment SBOM and license inventory describe the complete CI compliance environment, not only AetherOS runtime dependencies. The runtime dependency manifest separately identifies the dependencies declared by AetherOS.

When runtime dependencies are introduced, they must be reflected in \`pyproject.toml\` and the dependency audit must be reviewed for those exact dependencies. A green scan is a point-in-time result, not a permanent guarantee.
