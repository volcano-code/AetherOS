# Phase 1.2.1 — Hermes Tool Dispatch Compatibility Matrix

## Purpose

Identify every Hermes execution path that can cause an external effect, then establish one enforceable AetherOS policy boundary before exposing model-visible tools.

This document is an integration contract and source-audit checklist. It is **not** evidence that the pinned Hermes source has already been fully audited. The AetherOS integration currently pins `f7e2898aaefc8f967dbf7345e3999a65672fe60e`; every candidate entry point below must be verified against that exact checkout before implementation is considered complete. Current upstream documentation may describe newer APIs.

## Non-negotiable invariants

1. Hermes remains the sole Agent Runtime and owns its Agent Loop, provider calls, conversation/session store, and native tool semantics.
2. AetherOS must not add a second model/tool loop or copy raw Hermes transcripts into its Event Ledger.
3. Every external side effect must cross the same AetherOS authorization and Effect Kernel boundary, regardless of whether it was initiated by the model, a plugin, a scheduled job, a gateway message, or a child agent.
4. A child agent receives its own principal-scoped, task-scoped Permit. Parent permits are never implicitly inherited.
5. A permit is bound to one effect ID and an exact canonical action digest. It is consumed durably before dispatch.
6. A timeout, crash, or disconnect after dispatch-started is UNKNOWN until reconciled. UNKNOWN is never automatically replayed.
7. A capability manifest is policy metadata, not an OS sandbox. Enforcement must occur at the actual dispatch and execution boundary.
8. Existing Hermes user approval, profile isolation, prompt-cache, and tool semantics must be preserved as defense-in-depth.

## Compatibility matrix

The first column names the candidate path to inspect. "Documented" means the path is described by Hermes public documentation or by the existing AetherOS integration contract; it does not mean the pinned source has been verified line-by-line.

| Path / surface | Candidate Hermes entry point | External-effect exposure | Required AetherOS treatment | Audit status |
|---|---|---|---|---|
| Direct CLI / public runtime | `run_agent.AIAgent` → `run_conversation` → model function-call handling / tool registry | Model-issued tool calls | Intercept the canonical registry dispatch, not only the outer conversation call. Preserve tool schemas and result semantics. | Public facade confirmed by Phase 1 adapter; exact dispatch call chain pending pinned-source audit |
| Tool registry | Central tool registry / registered tool dispatch | All registered built-in and plugin tools | Single policy hook immediately before the concrete handler/backend; record tool name, schema/version digest, principal, task, and effect digest. | Candidate boundary; exact symbol and mutation hooks pending |
| Plugin command / hook | Public plugin context dispatch (e.g. `ctx.dispatch_tool`) | Plugins can invoke registered tools without a model tool-call event | Route plugin-originated dispatch through the same policy hook. Do not trust plugin identity or caller-supplied metadata as authorization. | Current upstream public docs describe this API; pinned-version compatibility pending |
| MCP server tools | MCP discovery, tool registration, and invocation | Remote server side effects; schema and server can change | Bind server identity, transport, tool name, and schema digest to capability review; enforce per-server allowlist and per-call Permit; treat tool output as untrusted. | AetherOS roadmap selects Hermes-native MCP; pinned dispatch path pending |
| Delegated / SubAgent work | Hermes delegation tool and child-agent runtime | Child agent can issue its own tools and spawn further work | Create a child task/principal scope and independent Permit budget. Parent approval does not authorize child effects. Enforce recursion, time, token, and concurrency budgets. | Hermes SubAgents selected by roadmap; exact child dispatch propagation pending |
| Gateway / messaging platforms | Platform adapter → gateway runner → AIAgent | User messages may initiate tool execution from remote channels | Resolve authenticated user and profile before task creation; apply the same dispatch gate; enforce channel/user policy and tenant isolation. | Current Hermes architecture documents the route; pinned-version verification pending |
| Scheduled / cron jobs | Scheduler → fresh AIAgent | Unattended execution can create effects without an interactive user present | Require a pre-authorized schedule identity, bounded capability set, expiry, budget, notification and reconciliation policy. Never infer blanket approval from schedule creation. | Hermes scheduling is in scope; pinned-version verification pending |
| Terminal / code execution backends | Terminal tool → backend selection (local/container/remote) | Arbitrary filesystem, process, network, and code effects | Authorize before backend selection; use isolated workspaces and least privilege; log backend identity and immutable workspace/task reference. A backend sandbox is a second boundary, not a substitute for Permit. | AetherOS security requirement; backend coverage audit pending |
| Browser / web actions | Browser/search/navigation tool handlers | Web transactions, account actions, downloads, untrusted page content | Separate read-only browsing from state-changing actions; require action-bound approval for consequential writes; defend against prompt injection and credential exfiltration. | Planned through Hermes tools; exact tool inventory pending |
| Skills / Skill-generated workflows | Skill selection and instructions that cause tool use | Skills can induce sequences of tool calls; skill content can be modified | Treat skill text as untrusted instructions, not authority. Pin skill identity/version/content digest and authorize every resulting effect independently. | Hermes Skills selected; AetherOS trust/version policy is contractual, runtime integration pending |
| Memory / context files | Memory provider and context-file loading/writing | Reads can leak data; writes can poison persistent state | Apply per-user/per-profile access controls, provenance, retention, correction and poisoning checks. Keep raw memory payloads/secrets out of the effect ledger. | Explicitly disabled in current Phase 1 smoke path; later integration |
| Internal read-only tools | Search, metadata, status, read-only retrieval | Usually no external mutation, but may expose private data or incur cost | Classify by data sensitivity and cost. Read-only does not mean unrestricted; enforce identity, scope, rate and budget policy. | Classification required during inventory |

## Source-audit procedure against the pinned Hermes checkout

Before coding the dispatch adapter:

1. Initialize `vendor/hermes` recursively and assert its gitlink equals the pinned SHA in `UPSTREAM.md`.
2. Locate the public `AIAgent` facade and follow the exact function-call path into the tool registry and handler invocation.
3. Enumerate registry registration, lookup, availability filtering, argument validation, dispatch, error wrapping, and plugin registration.
4. Trace MCP tools from server discovery through registry exposure to the final remote invocation.
5. Trace delegation into child-agent construction, context/profile inheritance, toolset filtering, and nested delegation.
6. Trace CLI, gateway, cron, plugin, and any worker/ACP entry points to determine whether they converge on the same dispatch function or bypass it.
7. Trace terminal/browser backends and identify the last AetherOS-controllable point before the external side effect.
8. Record exact file paths, symbols, source line ranges, and tests in the audit report. Do not rely on current upstream documentation as proof of behavior at the pinned commit.

## Required adapter contract

The integration should expose a narrow, typed dispatch boundary conceptually equivalent to:

- Input: authenticated principal, AetherOS task/execution IDs, Hermes session/profile reference, origin surface, tool identity, validated arguments, capability version, and cancellation/deadline context.
- Prepare: classify effect, canonicalize the action, calculate action digest, persist durable intent, and obtain the correct approval evidence.
- Authorize: issue a one-shot Permit bound to the effect ID and action digest.
- Dispatch: atomically consume Permit and persist dispatch-started before calling the original Hermes handler exactly once.
- Settle: persist success/failure and a bounded result digest; classify uncertain outcomes as UNKNOWN.
- Reconcile: use provider idempotency/query APIs where available; otherwise require an explicit operator decision. Never blindly retry UNKNOWN.
- Return: preserve Hermes' expected tool result/error contract without leaking AetherOS secrets or internal authorization material to the model.

The adapter must not silently convert a denied action into a successful-looking tool result. It must return a stable, non-sensitive denial/error representation compatible with Hermes' loop.

## Required test matrix

| Test | Expected result |
|---|---|
| Registered built-in tool dispatch | Exactly one policy decision and one handler invocation |
| Unknown/unregistered tool | Rejected before handler invocation |
| Invalid arguments | Rejected before intent/dispatch or classified as validation failure; no external call |
| Missing/expired/wrong-principal Permit | Denied; handler invocation count remains zero |
| Action arguments changed after approval | Digest mismatch; denied |
| Permit replay / concurrent duplicate | At most one dispatch-started transition wins |
| Plugin calls dispatch directly | Same policy boundary is enforced |
| MCP tool invocation | Server/tool/schema identity is included in authorization |
| MCP server or schema changes | Review required before new capability can be used |
| Child agent invokes a tool | Child-specific Permit required; parent Permit cannot be reused |
| Nested delegation | Independent scopes and bounded recursion/budget |
| Gateway and cron invocation | Same policy boundary; principal/schedule identity is authenticated |
| Crash before dispatch-started | Safe to resume preparation under state-machine rules |
| Crash after dispatch-started, before settlement | UNKNOWN; no automatic replay |
| Provider supports idempotency/query | Reconciliation uses provider contract and recorded key |
| Provider has no idempotency/query | No exactly-once claim; operator reconciliation required |
| Terminal/browser backend | Policy runs before side effect and backend isolation is verified separately |
| Prompt injection in tool/skill/page output | Untrusted content cannot grant authority or alter Permit |
| Sensitive result/secret in trace | Redacted; only bounded digest/metadata persisted |
| Existing Hermes approval/profile/cache behavior | No regression |

## Exit criteria — tools remain disabled until all pass

- [ ] Exact pinned-source call graph and bypass inventory reviewed.
- [ ] One canonical dispatch hook covers all supported effect-producing entry points.
- [ ] Built-in, plugin, MCP, delegated, gateway, cron, terminal, and browser paths are either protected or explicitly disabled.
- [ ] Child agents receive independent principal/task scopes and budgets.
- [ ] Effect intent, action-bound approval, one-shot Permit, dispatch-started, settlement, UNKNOWN, and reconciliation are wired to the real handler boundary.
- [ ] Failure-injection tests prove no blind replay after uncertain dispatch.
- [ ] Concurrency tests prove Permit cannot be consumed twice.
- [ ] Python 3.12/3.13 CI, static checks, and package checks pass.
- [ ] Hermes pinned-source tests and opt-in live smoke are recorded separately.
- [ ] Threat model, compatibility matrix, and operational limitations are updated.

**Release rule:** keep `enabled_toolsets=[]` in the Hermes adapter until the exit criteria are met. A partial integration may be tested behind a test-only fake tool registry, but must not be described as production-safe tool execution.
