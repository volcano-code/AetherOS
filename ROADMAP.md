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

References: [dispatch compatibility and safety gate](docs/PHASE_1_2_1_DISPATCH_COMPATIBILITY.md), [pinned Hermes source audit](docs/HERMES_DISPATCH_UPSTREAM_NOTES.md), [implemented registry slice](docs/PHASE_1_2_1_DISPATCH_IMPLEMENTATION.md), and [technology coverage matrix](docs/TECHNOLOGY_COVERAGE.md).
- [x] Inspect pinned model/registry/inline/plugin/MCP/delegation dispatch seams and publish exact source references with known bypasses.
- [x] Implement a host-scoped gateway with immutable action identity, explicit approver binding, expiry, durable permit consumption and conservative settlement.
- [x] Wrap admitted synchronous `aetheros_*` registry handlers; deny missing grants, changed arguments/schema/handler, revoked trust and changed capability pins.
- [x] Add failure/replay/concurrency tests and a provider-free probe that imports the actual pinned Hermes registry.
- [x] Add a dedicated Python 3.14 registry-probe CI job alongside Python 3.12/3.13 control-plane contracts.
- [x] Fix stale task-transition compare-and-append, orphan recovery before the execution record, and fresh-process circular imports.
- [ ] Audit the exact pinned Hermes source call graph for CLI, gateway, cron, plugin, MCP, delegation, terminal, browser, Skills, and memory entry points.
- [ ] Enforce one policy service through all required boundary adapters; do not assume a universal dispatch hook.
- [ ] Connect the gateway to authenticated full-runtime task execution and one real low-risk connector, including reconciliation.
- [ ] Require independent child-agent Permit scopes; parent permits are never inherited.
- [ ] Extend failure-injection coverage to actual MCP/schema changes, child delegation, startup features and sandbox/backend paths.
- [ ] Keep model-visible tools disabled until all exit criteria in `docs/PHASE_1_2_1_DISPATCH_COMPATIBILITY.md` pass.

### Phase 1.2.2 — reviewed development workspace tool

Implementation: [workspace task and worker](docs/PHASE_1_2_2_WORKSPACE_WORKER.md).

- [x] Prepare a bounded text replacement and unified diff; bind its review to task, Harness, worker and workspace identities.
- [x] Persist WAITING_APPROVAL and require the exact owner decision before launching a worker.
- [x] Keep effect authority in the parent and invoke a single fixed tool through a real pinned Hermes registry child process.
- [x] Replace an explicitly allowed existing text file with revision/root checks, cooperative locking and atomic replacement.
- [x] Handle denied/stale/uncertain changes without replay; exercise real writes, lost acknowledgement, transport failures and concurrent task claims.
- [x] Add the workspace probe to Python 3.14 cloud CI, separate from model/provider acceptance.
- [ ] Persist authenticated approval/review artifacts and provision isolated task workspaces.
- [ ] Connect real Agent-generated proposals after full-runtime admission/exclusion gates pass.
- [ ] Add bounded test execution and reviewed GitHub PR delivery.

### Phase 1.5 — Evidence & Effect Kernel hardening
- Integrate durable effect intent, policy/approval evidence, one-shot permit, dispatch-started, settlement, UNKNOWN, and reconciliation.
- Bind every permit to effect ID and action digest.
- Add provider idempotency keys where supported.
- Prevent automatic replay after an uncertain external effect.
- Wire the coordinator into one low-risk, testable external connector before expanding tool coverage.
- The first local filesystem connector is implemented in Phase 1.2.2; remote API idempotency and operational reconciliation remain pending.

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
