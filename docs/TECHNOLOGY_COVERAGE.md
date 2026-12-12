# AetherOS technology coverage matrix

This document distinguishes Hermes upstream capabilities from AetherOS-owned integration, planned work, and deliberate deferrals. An upstream feature is not counted as integrated until exercised through AetherOS.

## Delivery priority as of 2026-12-11

Phase 1.6 remains the implemented baseline. The next milestones are real-model
proposals (1.7), independent task evaluation (1.8), a complete task application
(1.9), then governed MCP and measured retrieval (1.10). See the
[delivery plan](DELIVERY_PLAN_2026_12.md). The latest inspected upstream release
is a version-assessment candidate; the existing Hermes gitlink has not changed.
[Runtime/version policy](adr/0006-evidence-led-runtime-evolution.md).

Technology selection follows an observed product requirement or measured task
failure. Planned coverage is not implementation evidence, and no claim is made
that every popular AI technology belongs in this project.

## Core runtime and agent capabilities

| Technology / capability | Strategic decision | Owner | Current status |
|---|---|---|---|
| Hermes Agent Loop / tool runtime | Adopt as sole runtime | Hermes | Pinned submodule and AIAgent adapter; default model-visible tools remain disabled |
| Real model / structured proposal | Hermes produces bounded data; existing services execute reviewed actions | Hermes + AetherOS | [Phase 1.7a](PHASE_1_7A_MODEL_ADMISSION.md) implements isolated AIAgent, a one-request broker, strict proposals and approval binding. Live model results remain pending. |
| Tool registry / function calling | Reuse Hermes registry with AetherOS governance | Hermes + AetherOS | Narrow synchronous registry gateway and actual pinned-registry worker probe implemented |
| Hermes Skills / progressive disclosure | Reuse native Skills and govern exact content/version | Hermes + AetherOS | Planned; no live Skill trust enforcement |
| MCP client/server tools | Reuse Hermes-native MCP with identity/schema review | Hermes + AetherOS | Planned in Phase 1.10; first admit read-only repository/Issue clients, not a general public MCP server |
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
| Effect Sandwich / action-bound approval | Prevent unauthorized or ambiguous effects | Workspace edits, isolated tests and create-only GitHub delivery use separate exact decisions and one-shot permits. Phase 1.5 records an authenticated owner decision through those original services without dispatching work; [implementation](PHASE_1_5_AUTHENTICATED_APPROVALS.md) |
| Capability-based authorization | Least privilege for tools and workers | Owner-scoped durable trust, revocation and session pin generations now guard existing workspace/registry consumers; [Phase 1.6](PHASE_1_6_DURABLE_CAPABILITY_ADMISSION.md). Administration remains trusted-host-only; the approval UI does not grant capabilities |
| Authorization generation / explicit migration | Prevent old actions regaining authority after a regrant or version round trip | Actions bind the exact grant and pin generations; migration binds owner/session/old pin/target grant and uses guarded append-only history. Durable recovery reads authority without granting again |
| Opaque approval credentials | Resolve the owner without accepting a browser-supplied identity | Host-provisioned 256-bit secrets, private verifiers, bounded expiry, revocation and exact credential-stream guards implemented; [code](../aetheros/approvals/credentials.py) / [contracts](../tests/test_approval_credentials.py). Account registration and SSO/MFA remain pending |
| Atomic decision attribution | Keep the original service decision and authenticated audit consistent | Immutable decision plans commit the source decision and authentication receipt in one guarded Ledger transaction; expiry is checked after acquiring the write lock. Exact duplicates read the original receipt; conflicts cannot replace it; [code](../aetheros/approvals/service.py) / [contracts](../tests/test_approval_service.py) |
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
| Repository retrieval / RAG | Source-version citations and measured context selection | Phase 1.10 plans a file/symbol/lexical baseline; embedding, hybrid retrieval and reranking require a measured need and comparison |
| Multi-Agent task graph | Parallelize and independently verify work | Hermes SubAgents upstream; AetherOS graph/budgets planned |
| Evaluation / trajectory scoring | Measure success, safety and long-horizon reliability | RSI contracts exist; Phase 1.8 plans independent task evaluation, with development fixtures and metrics starting in 1.7; no measured model task-success result yet |
| Observability / OpenTelemetry | Trace model, tools, tasks, effects and cost | Existing task/execution/session/Harness correlation is a foundation; real model usage capture is planned in 1.7 and task timelines/export in 1.9 |
| Sandboxed execution | Contain explicitly admitted execution paths | Fixed unittest profile uses inspected Linux Docker isolation and resource limits; host-supervised timeout, trusted daemon/kernel/image; other tools remain outside this boundary |
| Human-in-the-loop | Gate consequential actions | Chinese authenticated approval UI/API presents complete original edit/test/PR reviews and records exact owner approve/deny decisions. Review restoration, atomic receipts and owner isolation have local contract evidence; see [Phase 1.5 verification](PHASE_1_5_AUTHENTICATED_APPROVALS.md#verification) for actual cloud status |
| Controlled Harness RSI | Evidence-bound reversible improvement | Candidate/promotion contracts exist; full runner pending |

## Product and application capabilities

| Capability | Planned delivery | Status |
|---|---|---|
| Personal Dashboard / Agent Workspace | Conversation, active tasks, traces, status and controls | Planned |
| Task Center | Long-running lifecycle, checkpoints, approvals, recovery | Approval workbench implemented for host-admitted workspace/test/GitHub reviews; Phase 1.9 plans authenticated intake, orchestration commands and task/UNKNOWN views |
| Memory Center | Inspect, correct, export and delete user memory | Planned |
| Skills & Integrations Center | Install/review/disable Skills and MCP | Planned |
| Harness Lab | Compare candidate/baseline runs and approve Playbook releases | Planned |
| Security Center | Permissions, permits, audit trail and connector risk | Host credential issue/revoke CLI and authenticated receipt readback implemented; a general capability-admission, audit and connector-risk console remains planned |
| AI Software Engineering Agent | Issue → plan → code → tests → review → approved PR | Host-selected Issue intake, immutable association, reviewed Hermes edit, eight actual Docker regressions and production draft PR #15 verified. Its observation error was corrected independently without another write. Phase 1.5 adds an authenticated approval interface to the three original services; it does not retroactively authenticate the historical writer. LLM planning and broader autonomous task evaluation remain gated |

## Modern technology coverage

### Job-relevant capability backlog, not additional installed dependencies

| Capability | First milestone | Deliberate boundary |
| --- | --- | --- |
| Structured output / context engineering / bounded repair | 1.7 | One existing target file, one initial proposal plus at most one repair; no model-issued authority |
| Independent eval / cost and latency analysis | 1.7–1.8 | Real provider outcomes remain separate from deterministic contracts and connector writes |
| Web application / authenticated task APIs / progress streaming | 1.9 | Extend the current ASGI application first; a new web framework or frontend is a separate product decision |
| MCP / retrieval / reranking experiments | 1.10 | Govern actual dispatch; establish a lexical baseline before selecting embeddings or a vector database |
| Memory / Skills / Multi-Agent / A2A | Later, based on measured need | Upstream capability is not AetherOS admission or task evidence |
| FastAPI / LangGraph / LangChain familiarity | Separate learning or justified future integration | Not current project dependencies; no second Agent runtime for resume keywords |
| Java / Spring Boot / MySQL / Redis | Separate Java engineering track | This Python repository does not establish implementation experience in those technologies |
| SFT / LoRA / DPO / RLHF / Agentic RL | Out of the near-term application milestone | Declarative Harness experiments are not model training |

The architecture includes Hermes Agent runtime, Skills, MCP, future A2A, context/memory governance, multi-agent orchestration, durable execution, capability security, approvals, sandboxing, evaluation, observability, model routing, human review and controlled RSI. Issue provenance separates untrusted external requests from host authority; the Phase 1.5 workbench authenticates its own owner decisions without expanding execution authority. Not all planned capabilities are implemented, and the matrix does not claim to include every current technology or framework.

Do not add a second runtime, orchestration framework, vector/graph database, RL training stack, multimodal subsystem, A2A or Kubernetes solely to chase trends. Add them only when a measured product requirement justifies the complexity.

## Acceptance principle

### Phase 1.6 implementation and verification scope

The durable registry extends existing workspace and narrow synchronous Hermes
registry admission. Tests exercise separate SQLite connections and the same
atomic transition used in production; the required cloud probe uses independent
host processes and the pinned real workspace worker. The
[verification record](PHASE_1_6_DURABLE_CAPABILITY_ADMISSION.md#verification)
distinguishes deterministic contracts from actual runtime acceptance.

Implementation `e8ba613` and [draft PR #17](https://github.com/volcano-code/AetherOS/pull/17)
passed [push](https://github.com/volcano-code/AetherOS/actions/runs/48006968830)
and [PR](https://github.com/volcano-code/AetherOS/actions/runs/48007043679) CI,
both 9/9 jobs on attempt 1 with 697 contracts per Python version. The new
real-Hermes capability probe passed 17 checks, one real worker invocation and
zero consumer authority mutations. Existing runtime, browser, Docker and HTTPS
gates also passed; [raw reports and digests](evidence/phase1-6-ci-evidence-2026-12-08.json)
preserve their individual scopes.

This does not implement full Hermes dispatch policy, a capability administration
UI, or durable Docker/GitHub policy lifecycle. It preserves the existing
authenticated exact-action decision interface and the legacy in-memory path.
Model planning quality and autonomous coding success remain unmeasured here.

### Phase 1.5 implementation and current verification

The authenticated workbench is implemented in
[`6141deb`](https://github.com/volcano-code/AetherOS/commit/6141deb7a923465dd340b1a0dda632876978c543)
and [draft PR #16](https://github.com/volcano-code/AetherOS/pull/16), stacked on
PR #14. The recorded local gate passed **629 contracts**, including 59 new
contracts for credentials, CLI handoff, all three service adapters, atomic
decisions, expiry/revocation races, owner isolation and ASGI behavior. The local
loopback HTTP smoke passed eight checks over 22 requests with a separate server
restart and no worker/provider invocation. The implementation's
[push CI 47782146025](https://github.com/volcano-code/AetherOS/actions/runs/47782146025)
and [PR CI 47782197694](https://github.com/volcano-code/AetherOS/actions/runs/47782197694)
both completed with **9/9 successful jobs**. Individual browser and runtime
report details remain separate evidence scopes, recorded from their actual
outputs in [Phase 1.5](PHASE_1_5_AUTHENTICATED_APPROVALS.md#verification).

The base domain package remains standard-library-only. Optional Uvicorn serves
the packaged ASGI/UI application, while Playwright is a CI-only browser test
dependency. A browser check exercises review rendering and decision behavior;
it does not establish model planning, live provider publication or a general
autonomous coding success rate.

### Preserved Phase 1.4.1 evidence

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

Use four labels: implemented and tested, integrated but gated, planned, deferred. Every implemented claim must link to code, tests and reproducible CI/runtime evidence. A test count is evidence of that suite's scope, not task success, model quality or live provider reliability. Earlier host-prepared receipts remain historical host inputs; the Phase 1.5 authentication claim applies to its explicit HTTP boundary and atomic receipts. Phase 1.6 adds durable capability admission to its explicit workspace/registry consumers; full runtime authentication, SSO/MFA, artifact encryption and model-generated proposals remain separate work. See [Phase 1.2.1](PHASE_1_2_1_DISPATCH_IMPLEMENTATION.md), [Phase 1.2.2](PHASE_1_2_2_WORKSPACE_WORKER.md), [Phase 1.2.3](PHASE_1_2_3_WORKSPACE_REVIEW_RECOVERY.md), [Phase 1.2.4](PHASE_1_2_4_DURABLE_WORKSPACE_WORKFLOW.md), [Phase 1.2.5](PHASE_1_2_5_WORKER_OWNERSHIP.md), [Phase 1.3](PHASE_1_3_ISOLATED_TEST_EXECUTION.md), [Phase 1.4](PHASE_1_4_GITHUB_DELIVERY.md), [Phase 1.4.1](PHASE_1_4_1_ISSUE_LINKED_DELIVERY.md), [Phase 1.5](PHASE_1_5_AUTHENTICATED_APPROVALS.md), and [Phase 1.6](PHASE_1_6_DURABLE_CAPABILITY_ADMISSION.md).
