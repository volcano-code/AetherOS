# ADR 0003: Cloud-first development and local acceptance boundary

- Status: Accepted
- Date: 2026-11-30

> 2026-12-11 refinement: [ADR 0006](0006-evidence-led-runtime-evolution.md)
> permits opt-in model-provider acceptance in an explicitly authorized, bounded
> cloud environment. The local-only provider assignment below is superseded
> for that case; user-device/GPU acceptance remains local when required.

## Context

AetherOS has multiple dependent phases and a local workstation with valuable GPU and user-specific credentials. Requiring local setup after every small code change slows iteration and mixes development failures with environment-specific failures.

## Decision

Use GitHub as the canonical development environment for source changes, PR review, CI, deterministic integration tests, package builds, dependency/license reports, SBOM generation, and cloud-compatible benchmarks. Keep local execution for checks that genuinely require the user's environment.

## Cloud responsibilities

- Source review against pinned Hermes commit.
- Python 3.12/3.13 contract and subprocess tests.
- Static quality checks and package build/install.
- Dependency vulnerability audit, license inventory, SBOM.
- Fake-provider and fake-tool integration tests.
- Reproducible benchmark harness and CI artifacts.
- PRs remain reviewable and are not merged without authorization.

## Local acceptance responsibilities

- Live model-provider authentication and billable model calls.
- User's Hermes profile, provider configuration, and credentials.
- Local filesystem/browser/desktop permissions.
- RTX 5090 D GPU inference and VRAM/latency profiling.
- Long-running soak tests and user-specific deployment.

## Consequences

- Every PR states cloud-passed checks and local-only gaps separately.
- A green CI run does not imply a live provider, GPU, or local permission test passed.
- The final local acceptance bundle is produced after cloud phases are complete, avoiding repeated local environment churn.
