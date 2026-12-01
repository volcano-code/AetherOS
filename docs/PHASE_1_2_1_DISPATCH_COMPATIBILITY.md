# Phase 1.2.1 — Hermes Tool Dispatch Compatibility Matrix

## Purpose

Identify every Hermes execution path that can cause an external effect, then enforce one AetherOS authorization policy through the required boundary adapters before exposing model-visible tools. A single Python function does not cover every surface.

This document is an integration contract and release checklist for pinned Hermes `f7e2898aaefc8f967dbf7345e3999a65672fe60e`. The core model/registry/inline/plugin/MCP seams below have now been inspected at that revision; [the source audit](HERMES_DISPATCH_UPSTREAM_NOTES.md) records exact symbols and links. Full entry-point and backend containment remains incomplete. Source-audited, implemented in an isolated registry slice, and enabled in a live Agent are different statuses.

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

The initial executable slice admits explicit synchronous registry handlers only.
The worker still exposes no model-visible tools; this matrix must not be read as
an enablement list.

| Path / surface | Pinned Hermes entry point | Required AetherOS treatment | Verified status and boundary |
|---|---|---|---|
| Direct CLI / public runtime | `AIAgent._execute_tool_calls` → `agent.tool_executor` → `_dispatch_authorized_once` | Bind host identity and final arguments after middleware; preserve Hermes loop, tool results and native approvals. | Core executor source inspected. Complete CLI/worker bootstrap and provider-owned paths are not enabled or fully audited. |
| Tool registry | `ToolRegistry.dispatch` → `entry.handler` | Match immutable capability/schema/handler admission; consume a per-call permit durably before the original handler; record exceptions before Hermes normalizes them. | Selected boundary for the isolated synchronous-handler slice. Full built-in inventory and live runtime enablement remain pending. |
| Plugin dispatch | `PluginContext.dispatch_tool` → `registry.dispatch` | A wrapped admitted handler requires the same host-issued grant even without a model tool-call event. Plugin kwargs cannot authenticate a principal. | Exact route inspected. This does not constrain arbitrary Python in a plugin or plugin-loader side effects. |
| Inline / context / memory tools | `_resolve_sequential_dispatch` and `resolve_invoke_tool_executor` select handlers before registry dispatch | Separate adapters or explicit exclusion; independently authorize reads, writes and provider calls. | Bypass confirmed. Not covered by the registry slice. |
| Connector tools | `model_tools._execute_tool` → `dispatch_connector_call` | Bind connector identity, schema, principal and exact external action. | Registry bypass confirmed; not admitted in this slice. |
| MCP server tools | Registered MCP handler → `_make_tool_handler`; plugin `call_mcp` calls that handler factory directly | Bind server/transport/tool/schema identity; review schema drift, retries, result uncertainty and process startup before admission. | Handler and direct-plugin bypass inspected. MCP is not enabled by this change. |
| Delegated / SubAgent work | Inline `delegate_task` → `_dispatch_delegate_task` → child `AIAgent` | Create child principal/task scope, independent permits and bounded recursion/time/token/concurrency budgets. | Inline bypass and child construction inspected. Child authorization propagation and lifecycle containment remain pending. |
| Gateway / messaging platforms | Platform runner creates or resumes an Agent; `GatewayEventDispatcher` only renders progress | Authenticate channel user/profile before task creation; enforce authority at real execution boundaries. | UI dispatch is confirmed not to execute tools. Full gateway ingress/identity flow remains unaudited. |
| Scheduled / cron jobs | Scheduler-owned runtime and auxiliary scripts | Pre-authorized schedule identity, bounded capabilities, expiry, budget and reconciliation; schedule creation does not grant unlimited future effects. | Full pinned scheduler bootstrap/script audit pending; not enabled. |
| Terminal / code execution backends | Registry tools plus backend and nested execution/RPC paths | Separate per-call authority from OS/backend isolation; bind workspace/backend identity and nested calls. | Hosted policy lists separate sandbox primitives, but backend containment and nested execution are not admitted by this slice. |
| Browser / web actions | Browser and network handlers, platform-specific surfaces | Enforce data scope/cost for reads and action-bound approval for writes; isolate untrusted page content. | Concrete backend inventory and egress containment pending; not enabled. |
| Skills / Skill-generated workflows | Skill instructions plus tool use and possible inline shell features | Pin Skill contents; instructions cannot grant authority; authorize each resulting operation. | Separate non-tool host features identified in hosted policy; full Skill loading/inline-shell audit pending. |
| Memory / context files | Built-in and provider memory; context-file loading | Per-user/profile access, provenance, retention and correction; keep raw payloads out of the ledger. | Worker explicitly skips memory/context/background review. Registry-only coverage would be insufficient. |
| Internal read-only tools | Registry, inline, bridge or provider retrieval | Enforce identity, data sensitivity, cost and rate policy. Read-only labels are not permission grants. | Classification required per tool; no blanket admission. |

## Source-audit procedure against the pinned Hermes checkout

For each newly admitted runtime surface (the first registry slice is narrower than this full checklist):

1. Initialize `vendor/hermes` at the exact gitlink in `UPSTREAM.md`; the registry-only probe does not require nested optional submodules. Never use `--remote` to move the pin during a routine test.
2. Locate the public `AIAgent` facade and follow the exact function-call path into the tool registry and handler invocation.
3. Enumerate registry registration, lookup, availability filtering, argument validation, dispatch, error wrapping, and plugin registration.
4. Trace MCP tools from server discovery through registry exposure to the final remote invocation.
5. Trace delegation into child-agent construction, context/profile inheritance, toolset filtering, and nested delegation.
6. Trace CLI, gateway, cron, plugin, and worker/ACP entry points. Record the boundary adapters each requires instead of assuming they all converge on one dispatch function.
7. Trace terminal/browser backends and identify the last AetherOS-controllable point before the external side effect.
8. Record exact file paths, symbols, source line ranges, and tests in the audit report. Do not rely on current upstream documentation as proof of behavior at the pinned commit.

## Required adapter contract

The integration should expose a narrow, typed dispatch boundary conceptually equivalent to:

- Input: authenticated principal, AetherOS task/execution IDs, Hermes session/profile reference, origin surface, tool identity, validated arguments, capability version, and cancellation/deadline context.
- Prepare: classify effect, canonicalize the action, calculate action digest, persist durable intent, and obtain the correct approval evidence.
- Authorize: issue a one-shot Permit bound to the effect ID and action digest.
- Dispatch: durably consume Permit and persist dispatch-started before invoking the original Hermes handler at most once under that Permit. A crash between durable events must fail closed; this is not a universal exactly-once external-effect guarantee.
- Settle: persist success/failure and a bounded result digest; classify uncertain outcomes as UNKNOWN.
- Reconcile: use provider idempotency/query APIs where available; otherwise require an explicit operator decision. Never blindly retry UNKNOWN.
- Return: preserve Hermes' expected tool result/error contract without leaking AetherOS secrets or internal authorization material to the model.

The adapter must not silently convert a denied action into a successful-looking tool result. It must return a stable, non-sensitive denial/error representation compatible with Hermes' loop.

## Required test matrix

| Test | Expected result |
|---|---|
| Explicitly admitted registry handler | One valid grant leads to at most one original handler invocation; unsupported tools remain excluded |
| Unknown/unregistered tool | Rejected before handler invocation |
| Invalid arguments | Rejected before intent/dispatch or classified as validation failure; no external call |
| Missing/expired/wrong-principal Permit | Denied; handler invocation count remains zero |
| Action arguments changed after approval | Digest mismatch; denied |
| Permit replay / concurrent duplicate | At most one dispatch-started transition wins |
| Direct registry dispatch without a host-issued grant | Wrapped handler denies the call before any original handler invocation |
| Plugin direct MCP / inline / connector bypass | Identified as unsupported; registry tests do not count as coverage of these paths |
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
- [ ] One policy service is enforced by every required adapter for supported effect-producing entry points; no assumption of a single universal hook.
- [ ] Built-in, plugin, MCP, delegated, gateway, cron, terminal, and browser paths are either protected or explicitly disabled.
- [ ] Child agents receive independent principal/task scopes and budgets.
- [ ] Effect intent, action-bound approval, one-shot Permit, dispatch-started, settlement, UNKNOWN, and reconciliation are wired to the real handler boundary.
- [ ] Failure-injection tests prove no blind replay after uncertain dispatch.
- [ ] Concurrency tests prove Permit cannot be consumed twice.
- [ ] Python 3.12/3.13 CI, static checks, and package checks pass.
- [ ] Hermes pinned-source tests and opt-in live smoke are recorded separately.
- [ ] Threat model, compatibility matrix, and operational limitations are updated.

## Acceptance scope of the current increment

The deterministic contract tests and the optional offline probe of the actual
pinned `ToolRegistry` validate only explicitly admitted synchronous handlers.
The latter imports the registry without importing `model_tools` or `AIAgent`,
uses a harmless deterministic handler, and requires no provider API key. It
must verify the upstream pin before importing source. A skipped probe is not a
passing pinned-source integration test.

The increment must exercise host-owned identity, exact action/argument/schema
binding, missing/wrong/expired grants, replay, concurrent consumption, direct
registry denial, exceptions and unresolved outcomes. Raw handler results and
arguments must not be copied into the event ledger. Concrete test results
belong in the PR and cloud CI logs; this document does not assert that the full
release checklist above has passed.

**Release rule:** keep `enabled_toolsets=[]` in the Hermes worker until the full
exit criteria are met. An offline call through a real upstream registry proves
a more specific seam than a fake registry, but neither proves full Hermes Agent
execution, malicious-plugin isolation, an authenticated principal service or a
production-safe external-effect integration.
