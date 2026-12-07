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
