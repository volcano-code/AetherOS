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
  exercises the real pinned-Hermes worker, real isolated Docker tests, separate
  delivery approval and a simulated GitHub peer backed by independent Git
  objects. It records exact source/test/plan/effect identities, one dispatch
  and five create operations per attempt, immutable result readback and replay
  rejection. A second separately approved attempt loses its final response;
  read-only observation finds its PR while the original status stays UNKNOWN.
  The peer's two draft PRs and URLs are fixtures, not live provider writes.

- **Read-only GitHub interoperability** — a separate `github-read-only` artifact
  records production HTTPS transport reads of the current repository and base,
  exact file/tree checks and plan construction with **zero mutations**. This
  job has `contents: read`; its explicit ephemeral token is not part of the
  artifact. A passing read-only probe is not a successful live write test. The
  assistant's separate publication of a development PR is also not product
  connector evidence.

The compliance environment intentionally includes its audit/reporting tools. Therefore its environment SBOM and license inventory describe the complete CI compliance environment, not only AetherOS runtime dependencies. The runtime dependency manifest separately identifies the dependencies declared by AetherOS.

When runtime dependencies are introduced, they must be reflected in \`pyproject.toml\` and the dependency audit must be reviewed for those exact dependencies. A green scan is a point-in-time result, not a permanent guarantee.
