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

**Actual live acceptance result: pending verification.** Record the immutable
Actions URL, implementation SHA, baseline SHA, mutation count, exact branch/PR
identity and settlement/observation result before claiming live completion.
See [Phase 1.4.1](PHASE_1_4_1_ISSUE_LINKED_DELIVERY.md) for the source binding and
acceptance contract.

## Compliance scope

The compliance environment intentionally includes its audit/reporting tools. Therefore its environment SBOM and license inventory describe the complete CI compliance environment, not only AetherOS runtime dependencies. The runtime dependency manifest separately identifies the dependencies declared by AetherOS.

When runtime dependencies are introduced, they must be reflected in \`pyproject.toml\` and the dependency audit must be reviewed for those exact dependencies. A green scan is a point-in-time result, not a permanent guarantee.
