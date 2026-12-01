# AetherOS technology coverage matrix

This document distinguishes (a) capabilities supplied by the pinned Hermes runtime, (b) AetherOS-owned governance/control-plane work, (c) planned application work, and (d) deliberately deferred technologies. A technology is not "implemented" merely because it appears in this matrix or is present in a newer upstream Hermes release.

## Core runtime and agent capabilities

| Technology / capability | Strategic decision | Owner | Current status |
|---|---|---|---|
| Hermes Agent Loop / tool runtime | Adopt; keep as the only runtime | Hermes | Pinned submodule and public AIAgent adapter exist; live tool dispatch is disabled in the current AetherOS slice |
| Tool registry / function calling | Reuse Hermes registry; enforce one policy through required boundary adapters | Hermes + AetherOS | Narrow host-owned synchronous registry adapter implemented with an actual pinned-registry offline probe; full Agent tool execution stays disabled |
| Hermes Skills / progressive disclosure | Reuse native Skills; pin content/version digest and evaluate trust | Hermes + AetherOS | Planned; no AetherOS Skill trust enforcement in live dispatch |
| MCP client/server tools | Reuse Hermes-native MCP; review server identity, transport and schema digest | Hermes + AetherOS | Planned for governed dispatch |
| SubAgents / delegation | Reuse Hermes child-agent runtime; add independent AetherOS task identity, Permit and budget | Hermes + AetherOS | Upstream child-construction path inspected; AetherOS child-task integration, budgets and authorization are not implemented |
| A2A protocol | Add only after internal Agent Registry/task contracts stabilize | AetherOS integration | Deferred |
| Gateway / messaging channels | Reuse Hermes adapters; resolve authenticated principal before task creation | Hermes + AetherOS | Not yet integrated into AetherOS task control plane |
| Cron / scheduled work | Reuse Hermes scheduler where suitable; AetherOS owns authorization, durability and reconciliation | Hermes + AetherOS | Planned |
| Browser / computer use | Reuse Hermes tools; Playwright/DOM first, visual computer-use fallback where needed | Hermes + AetherOS | Not yet governed by AetherOS |
| Terminal / code execution | Reuse Hermes execution backends; add per-task workspace, isolation and effect governance | Hermes + AetherOS | Reviewed existing-text-file replacement runs in a dedicated registry worker; arbitrary commands/test execution and OS sandboxing remain unimplemented |
| Model routing / fallback | Use Hermes provider routing; AetherOS adds explicit allowlists, budget and route evidence | Hermes + AetherOS | Initial model-route allowlist exists; adaptive routing/budget optimization deferred |

## AetherOS control-plane capabilities

| Technology | Why it matters | Status |
|---|---|---|
| Append-only Event Ledger / Event Sourcing | Auditable task/effect facts and deterministic projection rebuild | Initial SQLite implementation exists |
| Effect Sandwich / action-bound approval | Prevent unauthorized or ambiguous external effects | Gateway now governs a real workspace file replacement through a child registry worker; exact host-owner receipts and WAITING_APPROVAL tested; live Agent and authenticated service remain pending |
| Capability-based authorization | Least privilege for tools, agents, and tasks | Manifest/trust contract exists; authenticated identity and persistent enforcement incomplete |
| One-shot Permit / idempotency | Prevent duplicate external effects | Durable consumption tested with two independent SQLite connections and restart; provider-specific idempotency and live connector integration incomplete |
| UNKNOWN + reconciliation | Correct handling of timeout/crash after dispatch | Gateway records uncertainty before Hermes error normalization; persistence-failure/restart tests preserve non-replayability; operational reconciliation connectors incomplete |
| Durable Execution / checkpoint / replay | Resume long-running work safely | Task transitions use snapshot-bound compare-and-append; host-confirmed orphan recovery covers the pre-execution-record crash gap; leases and full checkpoints remain planned |
| Memory / Context Engineering | Select, scope, retrieve, update and govern relevant context | Hermes memory is intentionally disabled in current AetherOS smoke path; AetherOS policies planned |
| Hybrid retrieval / RAG | Combine lexical and semantic retrieval with provenance/citations | Planned for application and memory use cases; not yet selected/implemented |
| Multi-Agent task graph | Parallelize work and verify independent outputs | Hermes SubAgents exist upstream; AetherOS task graph/budgets/evidence planned |
| Evaluation / trajectory scoring | Measure task success, tool correctness, safety and long-horizon reliability | RSI contracts exist; full evaluation runner and benchmark suite planned |
| Observability / OpenTelemetry | Trace model, tool, agent, task, effect and cost | Planned; must avoid sensitive prompt/secret leakage |
| Model routing / cost budgets | Optimize quality, latency and token cost | Route allowlist exists; dynamic policy and budget accounting planned |
| Sandboxed execution | Contain code, browser and plugin side effects | Not provided by capability metadata; real isolation boundary must be selected and tested |
| Human-in-the-loop | Gate consequential actions and production promotion | Reviewable file diff, task wait/decline/resume and exact receipt binding implemented; authenticated approval service/UI and persistent review artifacts planned |
| Controlled Harness RSI | Evidence-bound, reversible improvement | Candidate/promotion contracts exist; full experiment runner and release operations planned |

## Product and application capabilities

| Capability | Planned delivery | Status |
|---|---|---|
| Personal Dashboard / Agent Workspace | Conversation, active tasks, traces, status and controls | Planned |
| Task Center | Long-running task lifecycle, checkpoints, approvals, recovery | Planned |
| Memory Center | Inspect, correct, export and delete user memory under policy | Planned |
| Skills & Integrations Center | Install/review/disable Skills and MCP connections | Planned |
| Harness Lab | Compare candidate/baseline runs and approve Playbook releases | Planned |
| Security Center | Permissions, permits, audit trail and connector risk | Planned |
| AI Software Engineering Agent | Issue → plan → code → tests → review → approved PR | First host-prepared reviewed workspace edit implemented with a real registry subprocess; LLM planning, isolated tests and GitHub PR delivery remain planned |

## Modern technology coverage: what is in scope and what is not

The project intentionally includes the major engineering themes needed for production Agent systems:

- Agent Runtime and tool calling (Hermes).
- Agent Skills and progressive disclosure (native Hermes Skills, AetherOS governance).
- MCP and later A2A interoperability.
- Context Engineering and memory governance.
- Multi-Agent orchestration and independent worker permissions.
- Durable execution, checkpointing, replay and event sourcing.
- Capability-based security, action-bound approvals and real sandboxing.
- Agent evaluation, trajectory/trace analysis and regression benchmarks.
- Observability, latency/token/cost accounting and model routing.
- Human-in-the-loop controls and bounded self-improvement.
- Browser/terminal/code execution and real application delivery.

The following are not first-release requirements and must not be added solely to chase trends:

- A second competing Agent Runtime or multiple orchestration frameworks.
- A vector database or graph database before retrieval benchmarks demonstrate the need.
- Full RL/post-training or autonomous model-weight updates.
- Voice, video and multimodal workflows before a concrete user-facing task requires them.
- A2A before internal task identity, permissions and lifecycle contracts are stable.
- Kubernetes/microservices before deployment scale and isolation requirements justify them.

## Acceptance principle

Current dispatch implementation and reproducible checks are documented in
[Phase 1.2.1](PHASE_1_2_1_DISPATCH_IMPLEMENTATION.md) and the real filesystem
increment in [Phase 1.2.2](PHASE_1_2_2_WORKSPACE_WORKER.md). This matrix does not count
the offline registry slice as enabling all Hermes tools or all modern Agent
technologies.

For each technology, maintain one of four labels: **implemented and tested**, **integrated but gated**, **planned**, or **deferred**. Every "implemented" claim must link to code, tests and a reproducible CI or runtime artifact. Do not count an upstream feature as an AetherOS integration until it is exercised through AetherOS.
