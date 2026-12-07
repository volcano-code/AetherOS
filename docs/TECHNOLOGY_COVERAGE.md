# AetherOS technology coverage matrix

This document distinguishes Hermes upstream capabilities from AetherOS-owned integration, planned work, and deliberate deferrals. An upstream feature is not counted as integrated until exercised through AetherOS.

## Core runtime and agent capabilities

| Technology / capability | Strategic decision | Owner | Current status |
|---|---|---|---|
| Hermes Agent Loop / tool runtime | Adopt as sole runtime | Hermes | Pinned submodule and AIAgent adapter; default model-visible tools remain disabled |
| Tool registry / function calling | Reuse Hermes registry with AetherOS governance | Hermes + AetherOS | Narrow synchronous registry gateway and actual pinned-registry worker probe implemented |
| Hermes Skills / progressive disclosure | Reuse native Skills and govern exact content/version | Hermes + AetherOS | Planned; no live Skill trust enforcement |
| MCP client/server tools | Reuse Hermes-native MCP with identity/schema review | Hermes + AetherOS | Planned for governed dispatch |
| SubAgents / delegation | Reuse Hermes child runtime; independent permits and budgets | Hermes + AetherOS | Upstream path inspected; AetherOS child authorization not implemented |
| A2A protocol | Add after internal task/agent contracts stabilize | AetherOS | Deferred |
| Gateway / messaging channels | Reuse Hermes adapters and resolve authenticated principals | Hermes + AetherOS | Not integrated into task control plane |
| Cron / scheduled work | Reuse Hermes scheduler with AetherOS durability | Hermes + AetherOS | Planned |
| Browser / computer use | DOM/Playwright first; visual fallback when needed | Hermes + AetherOS | Not governed yet |
| Terminal / code execution | Keep model tools gated; admit host test profiles separately | Hermes + AetherOS | Reviewed text replacement plus separately approved fixed unittest execution in Linux Docker implemented; arbitrary commands and model-visible terminal paths remain gated |
| Model routing / fallback | Hermes routing plus explicit AetherOS allowlists/budgets | Hermes + AetherOS | Initial allowlist exists; adaptive routing deferred |

## AetherOS control-plane capabilities

| Technology | Why it matters | Status |
|---|---|---|
| Append-only Event Ledger / Event Sourcing | Auditable facts and deterministic projections | SQLite hash-chained streams and multi-stream atomic CAS batches implemented and tested |
| Effect Sandwich / action-bound approval | Prevent unauthorized or ambiguous effects | Workspace edits, isolated tests and create-only GitHub delivery use separate exact decisions and one-shot permits; authenticated approval service pending |
| Capability-based authorization | Least privilege for tools and workers | Manifest trust/version contracts exist; persistent admission/authentication incomplete |
| One-shot Permit / idempotency | Prevent duplicate external effects | Durable permit consumption and restart/replay tests exist; provider idempotency remains pending |
| UNKNOWN + reconciliation | Correct handling of uncertain effects | Workspace fencing and evidence-bound reconciliation implemented; GitHub partial delivery remains non-replayable with separate read-only remote observations, without automatic settlement or repair |
| Durable Execution / checkpoint / replay | Resume long-running work safely | Atomic review preparation/claim, fresh-process pending review restoration, durable local worker leases/heartbeat and cooperative write-boundary fencing tested; no automatic UNKNOWN replay or distributed failover |
| Worker fencing / ownership epochs | Exclude stale writers and late results | Exact per-effect revocation at the locked rename boundary, guarded settlement and new-process operational recovery tested; local trusted-worker scope |
| Review artifact persistence | Restore the exact reviewed change after service restart | Intrinsic artifact persistence plus atomic ledger reference, strict private file handling and fresh-process restoration tested; encryption/retention remain pending |
| Revision-bound test evidence | Verify the exact approved file snapshot and runtime policy | Independent allowlisted snapshots, separate test approval/one-shot dispatch, private output artifacts and fresh-process evidence readback implemented |
| GitHub Issue intake / source provenance | Bind external requests without trusting their instructions | Read-only exact-repository snapshots, private source artifacts, atomic host-owned task association and offline binding readback implemented; title/body grant no authority |
| Governed GitHub delivery | Tie tested code to exact reviewed external actions | Issue-linked v2 binding, mutation-boundary freshness and v1 history supported. The fresh 2026-12-07 writer created draft PR #15 with delivery `published` and effect `succeeded`; its original acceptance remains `failed` after observation `unknown`. A corrected separate read-only run matched the exact approved PR with 23 GETs and zero writes. The 2026-12-05 UNKNOWN history is retained; [evidence](PHASE_1_4_1_ISSUE_LINKED_DELIVERY.md#actual-run-evidence) |
| Harness policy canonicalization | Preserve every approved policy entry and its digest | Recursive string-key validation fixes lossy key coercion; eight regressions cover collisions, nested mappings, valid digest compatibility and deep immutability |
| Memory / Context Engineering | Scope, retrieve and govern context | Hermes memory disabled in current smoke path; AetherOS policies planned |
| Hybrid retrieval / RAG | Lexical + semantic retrieval with provenance | Planned; benchmark need not yet established |
| Multi-Agent task graph | Parallelize and independently verify work | Hermes SubAgents upstream; AetherOS graph/budgets planned |
| Evaluation / trajectory scoring | Measure success, safety and long-horizon reliability | RSI contracts exist; full runner/benchmark planned |
| Observability / OpenTelemetry | Trace model, tools, tasks, effects and cost | Planned with privacy-safe telemetry |
| Sandboxed execution | Contain explicitly admitted execution paths | Fixed unittest profile uses inspected Linux Docker isolation and resource limits; host-supervised timeout, trusted daemon/kernel/image; other tools remain outside this boundary |
| Human-in-the-loop | Gate consequential actions | Reviewable diff and immutable exact-request owner decision; fresh-process approved/denied restoration tested; authenticated UI/service pending |
| Controlled Harness RSI | Evidence-bound reversible improvement | Candidate/promotion contracts exist; full runner pending |

## Product and application capabilities

| Capability | Planned delivery | Status |
|---|---|---|
| Personal Dashboard / Agent Workspace | Conversation, active tasks, traces, status and controls | Planned |
| Task Center | Long-running lifecycle, checkpoints, approvals, recovery | Planned |
| Memory Center | Inspect, correct, export and delete user memory | Planned |
| Skills & Integrations Center | Install/review/disable Skills and MCP | Planned |
| Harness Lab | Compare candidate/baseline runs and approve Playbook releases | Planned |
| Security Center | Permissions, permits, audit trail and connector risk | Planned |
| AI Software Engineering Agent | Issue → plan → code → tests → review → approved PR | Host-selected Issue intake, immutable association, reviewed Hermes edit, eight actual Docker regressions and production draft PR #15 verified. Its later observation error was corrected and independently checked without another write. Standard CI for observer fix `91b240b` passed eight jobs in both runs with 570 contracts per Python version. LLM planning, authenticated approval UI and broader autonomous task evaluation remain gated; both current PRs are drafts and unmerged |

## Modern technology coverage

The architecture includes Hermes Agent runtime, Skills, MCP, future A2A, context/memory governance, multi-agent orchestration, durable execution, capability security, approvals, sandboxing, evaluation, observability, model routing, human review and controlled RSI. Issue provenance adds an implemented boundary between untrusted external requests and host authority. Not all planned capabilities are implemented, and the matrix does not claim to include every current technology or framework.

Do not add a second runtime, orchestration framework, vector/graph database, RL training stack, multimodal subsystem, A2A or Kubernetes solely to chase trends. Add them only when a measured product requirement justifies the complexity.

## Acceptance principle

Implementation `5439f2c689f597cae3312d503cf6855963840560` has verified
[push](https://github.com/volcano-code/AetherOS/actions/runs/47494865356) and
[PR](https://github.com/volcano-code/AetherOS/actions/runs/47494891956) CI evidence.
The later observer fix `91b240bbe2b2d8e007e59383dcabdea55fab6c50` passed
[push](https://github.com/volcano-code/AetherOS/actions/runs/47758739431) and
[PR](https://github.com/volcano-code/AetherOS/actions/runs/47758746178) CI, each
with eight successful jobs and 570 contracts per Python version. These counts
do not replace the original implementation's 566-test evidence.

The historical [2026-12-05 live run](https://github.com/volcano-code/AetherOS/actions/runs/47495055861)
remains evidence of a partial external effect and UNKNOWN; its exact 403
permission-policy cause was not established. After owner confirmation of
Actions PR permission, the fresh
[2026-12-07 writer](https://github.com/volcano-code/AetherOS/actions/runs/47756967424)
created [draft PR #15](https://github.com/volcano-code/AetherOS/pull/15), with five
POST 201 responses, ten journal events, delivery `published` and effect
`succeeded`. Its original overall `failed` report and `unknown` observation
remain unchanged. The corrected
[read-only follow-up](https://github.com/volcano-code/AetherOS/actions/runs/47758799616)
matched the same plan and PR with 23 GETs and zero writes, without changing
historical settlement. Product PR #15's own
[CI](https://github.com/volcano-code/AetherOS/actions/runs/47757130710) passed all
eight jobs on attempt 2; both it and
[development PR #14](https://github.com/volcano-code/AetherOS/pull/14) remain open
drafts and unmerged. Successful product publication, standard CI and historical
acceptance status are distinct claims.

Use four labels: implemented and tested, integrated but gated, planned, deferred. Every implemented claim must link to code, tests and reproducible CI/runtime evidence. A test count is evidence of that suite's scope, not task success, model quality or live provider reliability. Host-prepared receipts are not an authenticated approval application. See [Phase 1.2.1](PHASE_1_2_1_DISPATCH_IMPLEMENTATION.md), [Phase 1.2.2](PHASE_1_2_2_WORKSPACE_WORKER.md), [Phase 1.2.3](PHASE_1_2_3_WORKSPACE_REVIEW_RECOVERY.md), [Phase 1.2.4](PHASE_1_2_4_DURABLE_WORKSPACE_WORKFLOW.md), [Phase 1.2.5](PHASE_1_2_5_WORKER_OWNERSHIP.md), [Phase 1.3](PHASE_1_3_ISOLATED_TEST_EXECUTION.md), [Phase 1.4](PHASE_1_4_GITHUB_DELIVERY.md), and [Phase 1.4.1](PHASE_1_4_1_ISSUE_LINKED_DELIVERY.md).
