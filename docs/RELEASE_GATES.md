# Release and phase acceptance gates

## Gate A — source and provenance
- Exact Hermes gitlink SHA matches \`UPSTREAM.md\`.
- Upstream license and notices are preserved.
- No generated secrets, local state, databases, or personal data are committed.

## Gate B — correctness
- Python 3.12 and 3.13 CI passes.
- Compile, deterministic contract tests, and package installation pass.
- The scoped real-registry compatibility probe passes on Python 3.14 at the exact Hermes pin; its report is distinct from full-runtime/upstream acceptance.
- The real Docker probe and authenticated edit/test/delivery integration pass; a simulated provider is identified explicitly in its report.
- The real HTTP/Chromium approval gate passes owner isolation, complete review rendering, approve/deny, restart readback and zero execution. HTTP-only smoke cannot replace this gate.
- Tests cover invalid input, authorization denial, duplicate/replay behavior, failure, recovery, and data integrity for touched modules.

## Gate C — quality and supply chain
- Ruff correctness checks pass.
- Dependency vulnerability audit has no unresolved high/critical findings; exceptions require an explicit documented risk acceptance.
- License inventory and CycloneDX SBOM are generated and retained as CI artifacts.
- New runtime dependencies have a rationale, license, maintenance assessment, and lock/update strategy.

## Gate D — architecture
- Hermes remains the sole Agent Runtime.
- AetherOS task/effect facts have one authority: the Event Ledger.
- Unknown external effects are not automatically replayed.
- Capability declarations are not described as OS sandbox enforcement.
- RSI candidates are declarative, independently evaluated, and human-approved.

## Gate E — operational acceptance
- Cloud integration tests pass with deterministic fake services.
- Live provider/API tests are clearly marked opt-in and potentially billable.
- Local-only requirements are collected into the final acceptance bundle.
- No phase is called production-ready solely because its unit tests pass.

## Gate F — bounded model application milestones (planned)

These gates apply to the [next delivery milestones](DELIVERY_PLAN_2026_12.md);
they do not retroactively change the scope of Phase 1.6 evidence.

- Phase 1.7a: exact-version complete AIAgent admission covers imports/plugins,
  runtime home, environment, provider endpoints, auxiliary requests and shutdown.
  A real provider smoke is separate from offline/fake-runtime tests. Credential
  or quota absence is reported as blocked, without skip-to-pass.
- Phase 1.7b: a real model produces a validated revision-bound proposal; separately
  approved execution and real tests verify it. Live GitHub delivery has its own
  opt-in receipt. Every modified repair action needs a fresh exact review.
- Phase 1.8: a versioned task manifest fixes splits, budgets and independent
  oracles before tuning. Reports include all attempts, denominators, blocked
  cases, first/final success, tokens/cost when available, latency and limitations.
  Held-out checks cannot be edited by the agent or fed into its repair loop.
- Phase 1.9: authenticated intake and orchestration preserve owner isolation,
  original decision-only approvals and existing effect settlement. The complete
  user journey includes denial, budget exhaustion, restart and UNKNOWN views.
- Phase 1.10: each MCP route has an admitted identity/schema/transport/dispatch
  boundary. Retrieval evaluations record source revisions and compare an explicit
  baseline before claiming quality or efficiency gains.
- Upstream features, installed dependencies, contract counts and a polished UI
  are not substitutes for real task-outcome evidence.
