# Changelog

## Unreleased

### Phase 1.4.1 — Issue-linked delivery

- Add a strict read-only GitHub Issue client, private immutable source snapshots and atomic task/Issue association with explicit trusted-host owner, goal and Harness.
- Bind Issue identities and source/artifact/Ledger digests into version 2 delivery approval and result evidence; preserve version 1 unbound review compatibility and offline historical reads.
- Revalidate the original open Issue before claim and each remote mutation. Reject stale sources without automatic refresh or replay; retain UNKNOWN after uncertain partial effects.
- Add a PR provenance block with Issue URL and source/test digests, keeping raw Issue text outside the PR and Ledger.
- Extend the standard Hermes/Docker plus simulated-provider delivery probe to 20 checks, and actual read-only HTTPS to five checks/nine GET requests including Issue #13.
- Implement a separate owner-manifest-controlled one-shot live acceptance workflow using real Hermes/Docker and the production GitHub writer. Actual writer outcome and immutable run evidence are **pending verification**.

### Fixed

- Reject non-string Harness policy keys recursively instead of coercing them with `str()`, which could silently discard distinct approved entries through collisions. Valid string-key policies retain their canonical digest and deep immutability. Eight regression tests cover invalid and colliding keys, nested collections, digest stability and mutation isolation.
- Preserve the affected `7079d3f` source as the live acceptance baseline, add those eight regression tests, and restrict the acceptance's product replacement to `aetheros/harness/schema.py`. The baseline must reproduce the bug before the reviewed fix passes the same suite; no baseline or live success is inferred merely from adding the workflow.

### Added
- Initial AetherOS Phase 0 repository scaffold.
- Phase 1 isolated subprocess adapter for the pinned Hermes `run_agent.AIAgent` public facade.
- Ledger-backed TaskOrchestrator correlating task, execution, Hermes session, and Harness digests.
- Explicit live Hermes smoke script; model-visible toolsets remain disabled until Effect Kernel dispatch integration.
- Task state transition contract.
- Immutable, content-addressed Harness specification.
- Action-digest-bound human approval contract.
- Conservative controlled-RSI promotion gate.
- Hermes runtime adapter protocol and pinned submodule provenance.
- Agnes-inspired ADR for Event Ledger, Effect Sandwich, capability governance, and two-level RSI.
- SQLite hash-chained Event Ledger with deterministic replay and task projection.
- Effect Coordinator with durable intent, one-shot permit, settlement, UNKNOWN, and reconciliation states.
- Exact-digest capability trust and session version pin contracts.
- Session-scoped learning and evaluation-bound cross-task Playbook promotion.
- Deterministic fault-path tests for tampering, stale writers, permit reuse, crash recovery, and RSI promotion gates.
