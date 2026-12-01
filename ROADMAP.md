# AetherOS Roadmap

## Frozen scope

- Base runtime: NousResearch Hermes Agent (sole Agent Runtime).
- Project scale: Full.
- RSI: controlled Harness and declarative Playbook optimization only.
- Product: Personal Super Agent with long-running tasks, memory, Skills, tools, dynamic specialist agents, and governed external actions.
- Agnes Harness: architectural reference for Event Ledger, Effect Sandwich, capability governance, version pinning, and two-level learning. No second runtime or Agnes code dependency.

## Phases

### Phase 0 — provenance and safe bootstrap
- Pin Hermes as a Git submodule and preserve its upstream license/history.
- Establish repository provenance, CI, architecture decisions, and deterministic contract tests.
- Run the Hermes upstream baseline in its own supported development environment.
- Complete selected dependency/SBOM/license audit.

### Phase 1 — Hermes integration and ledger-backed task core
- [x] Implement an isolated Hermes Runtime Adapter around the pinned public `run_agent.AIAgent` facade.
- [x] Establish task ID, AetherOS execution ID, Hermes session ID, and Harness digest correlation.
- [x] Integrate the SQLite Event Ledger into task lifecycle.
- [x] Rebuild task state from verified event streams.
- [x] Add deterministic fake-Hermes subprocess tests and orphaned-task recovery.
- [ ] Run the explicit live Hermes smoke test in the user's configured Hermes environment.
- [ ] Record Hermes upstream baseline test results.
- [ ] Integrate the Effect Kernel into actual Hermes tool dispatch before enabling any model-visible tools.
- Do not duplicate Hermes transcript or model/tool loop.

### Phase 1.2.1 — Hermes dispatch compatibility and Effect Kernel wiring

Design references: [dispatch compatibility and safety gate](docs/PHASE_1_2_1_DISPATCH_COMPATIBILITY.md), [newer Hermes upstream dispatch notes and pin caveat](docs/HERMES_DISPATCH_UPSTREAM_NOTES.md), and [technology coverage matrix](docs/TECHNOLOGY_COVERAGE.md).
- [ ] Audit the exact pinned Hermes source call graph for CLI, gateway, cron, plugin, MCP, delegation, terminal, browser, Skills, and memory entry points.
- [ ] Publish the source-backed Tool Dispatch Compatibility Matrix with exact file/symbol references.
- [ ] Select one canonical handler-dispatch interception point and prove all supported effect paths converge on it.
- [ ] Wire durable intent, action-digest-bound approval, one-shot Permit, dispatch-started, settlement, UNKNOWN, and reconciliation around the real handler.
- [ ] Require independent child-agent Permit scopes; parent permits are never inherited.
- [ ] Add bypass, concurrency, replay, crash, timeout, MCP schema drift, plugin, and delegation failure-injection tests.
- [ ] Keep model-visible tools disabled until all exit criteria in `docs/PHASE_1_2_1_DISPATCH_COMPATIBILITY.md` pass.

### Phase 1.5 — Evidence & Effect Kernel hardening
- Integrate durable effect intent, policy/approval evidence, one-shot permit, dispatch-started, settlement, UNKNOWN, and reconciliation.
- Bind every permit to effect ID and action digest.
- Add provider idempotency keys where supported.
- Prevent automatic replay after an uncertain external effect.
- Wire the coordinator into one low-risk, testable external connector before expanding tool coverage.

### Phase 2 — Personal Memory and Context
- Integrate Hermes memory/provider capabilities rather than reimplementing memory storage.
- Add AetherOS user profile and task-context policy.
- Add session-scoped learning entries with evidence references and privacy controls.
- Add memory conflict, retention, correction, and user-control tests.

### Phase 3 — Harness, Skills, and capability governance
- Version Harness specifications and record immutable digests.
- Reuse Hermes Skills and MCP; add AetherOS trust review and session version pins.
- Require exact-digest review for changed capability manifests.
- Keep manifest declarations separate from actual OS sandbox enforcement.

### Phase 4 — Dynamic Multi-Agent orchestration
- Build Supervisor and specialist-worker contracts on top of Hermes SubAgents.
- Add task delegation, budgets, cancellation, independent review, and event correlation.
- Add A2A only after internal task/agent contracts are stable.
- Ensure each worker's external effects use the same Effect Kernel.

### Phase 5 — Always-on Personal Agent
- Add event-triggered and scheduled tasks using Hermes scheduling where appropriate.
- Add durable pause/resume and process-restart recovery.
- Add Browser/Playwright integration and event notifications.
- Reconcile uncertain external operations before any new dispatch.

### Phase 6 — Controlled two-level RSI
- Session-level learning remains scoped and cannot publish global Harness changes.
- Aggregate cross-task evidence into versioned declarative Playbook candidates.
- Run isolated probes on fixed tasks and sealed OOD sets.
- Bind evaluations to candidate, baseline, benchmark, OOD, model route, and budget digests.
- Require minimum evidence, no safety regression, bounded OOD regression, and human approval.
- Keep source-code/model-weight/security-policy modification out of scope.

### Phase 7 — Security, Evaluation, and Observability
- Add threat-model-driven prompt injection, malicious Skill/MCP, capability, replay, and memory-poisoning tests.
- Add crash/fault injection around dispatch and settlement.
- Add ledger integrity checks and privacy-safe traces.
- Measure task success, recovery, duplicate-effect prevention, latency, token cost, and OOD generalization.

### Phase 8 — Product delivery
- Deliver Personal Dashboard, Agent Workspace, Task Center, Memory Center, Skills/Integrations, Harness Lab, and Security Center.
- Add deployment, migrations, backup/restore, CI/CD, docs, demos, and benchmark report.
- Publish only after reproducible end-to-end acceptance tests pass.

## Non-goals for the initial release

- A second Agent Runtime alongside Hermes.
- Autonomous modification of source code or model weights.
- Unbounded autonomous operation.
- Unreviewed permission expansion.
- Claiming exactly-once effects for arbitrary third-party APIs.
- Treating capability manifests as OS sandbox enforcement.
- Adding frameworks solely to increase the technology count.
