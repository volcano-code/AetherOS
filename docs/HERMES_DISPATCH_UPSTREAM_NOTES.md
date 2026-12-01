# Hermes dispatch audit at the pinned revision

## Evidence and scope

This audit reads source at the AetherOS gitlink
`f7e2898aaefc8f967dbf7345e3999a65672fe60e`. The previous note relied on a newer
upstream snapshot; those observations are superseded by the pinned-source
findings below. No submodule update is required for the narrow registry adapter.

The reviewed core paths establish where a registered handler executes and where
that path is bypassed. They do **not** establish complete CLI, gateway, scheduler,
ACP, browser, terminal, plugin-loader or child-agent containment. Source review,
an offline probe of the pinned registry, full Hermes tests, and a provider-backed
live conversation are separate evidence levels.

## Verified dispatch paths

All links in this section refer to the exact pinned revision.

| Surface | Verified call path | Consequence for AetherOS |
|---|---|---|
| Model tool batch | `AIAgent._execute_tool_calls` chooses sequential, concurrent or segmented execution in `agent.tool_executor`; `_run_agent_tool_execution_middleware` ultimately calls `_dispatch_authorized_once` | A common model-call boundary exists, but it is not the only execution entry point in the process. |
| Sequential registered tool | `_resolve_sequential_dispatch` selects `model_tools.handle_function_call`; `_execute_tool` selects `registry.dispatch`; `ToolRegistry.dispatch` calls `entry.handler` | A wrapper around the admitted handler sees the handler arguments after Hermes' native checks and runs inside Hermes' exception-normalization boundary. |
| Concurrent registered tool | Concurrent batch worker uses `_run_agent_tool_execution_middleware`, then `agent._invoke_tool` / `agent_runtime_helpers.invoke_tool`, then `handle_function_call` and registry dispatch | Per-call host authority must propagate explicitly; observation callbacks are insufficient authority. |
| Inline tools | Sequential resolution selects `INLINE_TOOL_EXECUTORS`, delegation, context-engine tools or memory-provider tools before the registry; `invoke_tool` has its own inline selection | A registry-only adapter does not protect these paths. |
| Connector tools | `model_tools._execute_tool` calls `dispatch_connector_call` directly for connector names | Connector handlers bypass `ToolRegistry.dispatch`; exclude them from the initial adapter. |
| Plugin tool dispatch | `PluginContext.dispatch_tool` calls `registry.dispatch` with the manager's profile scope and optional parent-agent metadata | An installed handler wrapper can cover this route, provided the call carries an independent host-issued grant. Caller kwargs are not authenticated identity. |
| Plugin direct MCP | `PluginContext.call_mcp` checks its MCP server allowlist, then calls `_make_tool_handler(server, tool, timeout)(args)` | This route bypasses both `model_tools` and the registry. A registry wrapper does not cover it. |
| Delegation | The inline `delegate_task` path calls `agent._dispatch_delegate_task`; child construction creates another `AIAgent` | A parent handler grant cannot authorize child calls. Child identity, budgets and independently issued permits remain separate integration work. |
| Gateway stream presentation | `GatewayEventDispatcher._dispatch_tool_call` formats `ToolCallChunk` and enqueues a progress line | This is **UI delivery**, not tool execution or an authorization boundary. The earlier description was incorrect. |

### Exact source locations

- [Agent executor](https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/agent/tool_executor.py):
  `_pre_tool_block` lines 659–673, `_dispatch_authorized_once` lines 676–756,
  `_run_agent_tool_execution_middleware` lines 759–849, concurrent worker near
  line 1355, `_resolve_sequential_dispatch` near line 1693.
- [Single-tool runtime helper](https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/agent/agent_runtime_helpers.py):
  `invoke_tool` lines 2050–2132.
- [Model-tools orchestration](https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/model_tools.py):
  `_apply_request_middleware` lines 779–789, `_pre_dispatch_guards` lines
  792–827, `_execute_tool` lines 849–879, `handle_function_call` lines 906–1010.
- [Registry](https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/tools/registry.py):
  `ToolEntry` near line 216, `get_entry` near line 662, `register` lines
  840–915, `dispatch` lines 1066–1102.
- [Inline executors](https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/agent/inline_tool_executors.py):
  inline table lines 301–368, `resolve_invoke_tool_executor` lines 376–391,
  `pre_registry_route` lines 406–428.
- [Plugin context](https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/hermes_cli/plugins_context.py):
  `call_mcp` lines 311–340, `dispatch_tool` lines 485–494.
- [MCP handlers](https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/tools/mcp_tool_handlers.py):
  retry/recovery paths lines 404–574, `_make_tool_handler` lines 833–931.
- [Delegation implementation](https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/tools/delegate_tool.py)
  and [public runtime facade](https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/run_agent.py).
- [Gateway stream events](https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/gateway/stream_dispatch.py):
  presentation-only dispatch lines 51–81.

## Authorization and failure semantics

### Plugin hooks are not a fail-closed enforcement boundary

`_pre_tool_block`, `_pre_tool_block_message`, `_apply_request_middleware` and
the plugin portion of `_pre_dispatch_guards` catch exceptions and continue.
Hooks and middleware may also replace arguments. An AetherOS authorization made
before these rewrites would not necessarily describe the final handler call.
Do not implement the safety boundary as a `pre_tool_call` plugin alone.

Hermes' `_run_agent_tool_execution_middleware` prevents repeated invocation of
its authorized execution callback during one model-tool pipeline, but this is
an in-process guarantee. It does not replace AetherOS' durable one-shot permit
across competing workers, process failure or restart.

### Record uncertainty before Hermes normalizes it

`ToolRegistry.dispatch` catches handler exceptions and returns a JSON error.
`model_tools.handle_function_call` also converts exceptions into tool results.
A returned string therefore does not prove that an external effect succeeded,
or that an error occurred before the external effect. The AetherOS wrapper must
record dispatch-started before calling the original handler, record uncertainty
on an exception before it reaches Hermes' catch block, and preserve the tool's
result contract. Returning an error object alone is not reconciliation evidence.

For MCP, the pinned implementation already distinguishes several ambiguous
cases: write-capable session/transport failure and in-flight stdio child death
produce `outcome_uncertain` without automatically replaying that write. Other
paths may retry after authentication recovery or a positively read-only
classification. These policies need separate review before MCP is admitted;
server-supplied `readOnlyHint` and a normal-looking result cannot by themselves
establish AetherOS authorization or provider idempotency.

### Registry identity can change

Registration has global, profile and session overlays. `ToolEntry` has identity
semantics, and a same-toolset re-registration can replace a handler. Admission
must bind the exact entry/handler and schema, then reject drift at dispatch.
Tool visibility, a `check_fn`, or a matching tool name is not sufficient.

`tools.arg_validation.check_tool_args` checks selected argument names and
missing required fields; it is not a general JSON-Schema or value-type
validator. Open/union third-party schemas can bypass these checks. Exact
argument-digest binding is still required, and each admitted tool needs an
explicit input contract rather than relying on registry validation alone.

`pre_registry_route(name, agent)` in the inline executor module identifies names
that take alias, bridge, inline, connector, context-engine or memory-provider
routes instead of the registry. This is a useful upstream classification seam
for a later full-runtime adapter. Importing it also imports runtime modules; the
offline registry probe deliberately avoids that dependency graph.

## Scope of the first executable slice

The Phase 1.2.1 implementation is limited to **explicitly admitted synchronous
registry handlers** in a trusted host process. It is tested without a model,
provider credentials, network connector, browser, terminal or scheduler.

The host owns principal/task/execution/session/profile/origin identity and the
capability/schema/handler snapshot. Model arguments and plugin kwargs cannot
create this authority. A specific call requires a matching one-shot permit.
Each wrapped handler verifies its grant before entering the original handler;
direct registry callers without that grant are denied. No global Hermes loop
replacement, transcript copy, submodule mutation or tool-schema rewrite is
needed for this slice.

This is not protection against arbitrary malicious Python running in the same
process: such code can call a captured original function or mutate runtime
objects. Plugin admission, process isolation, authenticated host sessions and
OS/backend containment are still required for deployment. AetherOS' default
worker continues to expose `enabled_toolsets=[]`.

## Offline pinned-registry probe

`tools.registry` is a small import leaf. Import and registration use the
standard library and `hermes_constants`. Synchronous dispatch additionally loads
`tools.hosted_tool_policy`, `tools.environments.sandbox_scope`, `hermes_scope`
and `tools.arg_validation`. The environments package initializer imports
`BaseEnvironment` and shared utilities; `hermes_yaml` therefore also requires
`ruamel.yaml==0.18.16`, as pinned by upstream. A real isolated import probe
confirmed this indirect dependency; do not stub the hosted policy to hide it.
Importing `model_tools` is avoided because it performs built-in and plugin
discovery before toolset selection.

The probe must first verify the submodule commit against the recorded pin and
use an isolated temporary profile. It should exercise the real upstream
`ToolRegistry`, with a harmless deterministic handler, while separately proving
that unsupported paths are not enabled. A passing probe is evidence for that
registry seam only; it is not a passing Hermes upstream suite or live Agent run.

The pinned [upstream project metadata](https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/pyproject.toml)
comments identify Python 3.14 as the supported runtime. Its broader
`>=3.11,<3.15` metadata range preserves older-install update compatibility, and
its direct runtime dependencies are gated on Python 3.14. AetherOS control-plane
contracts on Python 3.12/3.13 must not be presented as full Hermes runtime
validation. Use a separately prepared compatible Hermes interpreter for the
provider-backed worker.

## Remaining release gates

1. Authenticate host principals and persist capability admission; current domain
   receipts and host-owned objects are not a complete identity service.
2. Close or explicitly disable inline, connector, direct MCP, plugin-loader,
   child-agent, gateway, cron, ACP and provider-owned execution paths.
3. Review startup and non-tool host features. The pinned
   [hosted policy](https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/tools/hosted_tool_policy.py)
   distinguishes tool allowlists from context files, Skills, MCP stdio,
   background review, shell hooks and other host features. Empty toolsets do
   not create an OS sandbox. The current worker explicitly skips memory,
   context files and background review; broader containment remains pending.
4. Preserve profile/session isolation, argument semantics, prompt-cache
   invariants and Hermes' native user approval behavior in full-runtime tests.
5. Complete cloud contracts/package checks, then record the full upstream test
   and opt-in provider smoke results separately before production enablement.
