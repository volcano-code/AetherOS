# Cloud-first development workflow

## Objective

AetherOS development is cloud-first. GitHub is the canonical source of truth for code, reviews, CI, compliance reports, and release artifacts. The local RTX 5090 D workstation is reserved for acceptance tasks that cannot be faithfully completed by GitHub-hosted runners: live provider credentials, the user's Hermes data/configuration, local filesystem/browser permissions, GPU inference, and long-duration resource measurements.

## Repository and branch rules

- \`main\`: released, reviewed code only.
- \`develop\`: integration target for completed phase PRs.
- \`feat/<scope>\`: focused feature branches.
- \`fix/<scope>\`: bug fixes.
- \`release/<version>\`: release hardening.
- Stack PRs only when there is a real dependency; describe the base branch explicitly.
- Do not force-push or merge a PR without an explicit project-owner decision.
- Every PR must state scope, design, tests, security implications, migration impact, and remaining local-only checks.
- A green CI run is necessary, not sufficient, for phase acceptance.

## Cloud CI layers

1. **Contracts** — Python 3.12/3.13 compile and deterministic standard-library tests.
2. **Quality** — Ruff static checks for correctness and common defects.
3. **Package** — build wheel/sdist, install the wheel, and import the installed package outside the checkout.
4. **Compliance** — dependency vulnerability audit, license inventory, and CycloneDX SBOM artifact.
5. **Upstream provenance** — verify the Hermes submodule URL and exact pinned gitlink SHA without downloading the submodule.
6. **Integration** — fake Hermes subprocess tests run in the control-plane matrix. A separate Python 3.14 job initializes the exact Hermes gitlink, installs only `ruamel.yaml==0.18.16`, and probes real registry dispatch plus approved workspace file changes through child workers, without providers or plugin discovery. Full upstream and live-model tests remain separate opt-in acceptance, not claims made by these probes.
7. **Isolated execution and delivery** — real Linux Docker containment and the pinned Hermes worker exercise the edit/test/delivery chain. CI's authenticated-approval mode records three owner decisions before execution. The GitHub peer in this chain is an explicit fixture; its writes are not live publication evidence.
8. **Read-only provider interoperability** — production GitHub HTTPS reads verify the selected Issue and exact Git objects without mutation authority. Live publication has its own owner-reviewed one-shot workflow and immutable evidence.
9. **Approval browser** — real Chromium drives the ASGI workbench over HTTP, including owner isolation, full review text, approve/deny, logout and process-restart readback. Its worker rejects execution. Only synthetic screenshots and sanitized reports are retained.

## Reproducibility

- Python version is explicit in CI.
- Hermes is pinned by gitlink SHA; never track a moving branch in a reproducible test.
- Runtime dependencies must be declared in \`pyproject.toml\`, reviewed, and included in compliance reports.
- Do not add a dependency solely for convenience if the standard library or an existing Hermes interface is sufficient.
- Generated SBOM, license, and audit reports are CI artifacts; do not commit environment-specific reports.
- The core package has no third-party runtime dependency. The `web` extra pins Uvicorn; compliance installs that extra and records its resolved environment. Playwright is pinned in the browser job, outside the application dependency set. See [ADR 0004](adr/0004-authenticated-approval-boundary.md#dependency-decision) for the update boundary.

## Local-only acceptance boundary

Cloud CI cannot prove access to the user's secrets, local Hermes profile, local browser sessions, GPU, or physical filesystem. These checks are deferred until the cloud phase is complete. Live model smoke tests may incur provider charges and must be explicitly invoked by the user.

## Phase completion

A phase is cloud-ready when:
- all relevant CI jobs pass on the phase head commit;
- PR diff is reviewed and architecture docs match implementation;
- tests cover success, rejection, failure, recovery, and relevant concurrency paths;
- security and dependency reports are retained;
- known gaps are listed with an owner and an explicit local/cloud acceptance method.
