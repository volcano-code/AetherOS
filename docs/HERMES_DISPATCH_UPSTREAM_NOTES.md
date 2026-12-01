# Hermes dispatch upstream notes (version caveat)

## Why this note exists

AetherOS currently pins Hermes at `f7e2898aaefc8f967dbf7345e3999a65672fe60e`. During Phase 1.2.1 planning, GitHub code search exposed newer upstream source at commit `c700d85c43541e6193a042262a98867c6c7c2d16`. The newer source is useful for identifying likely integration seams, but it is **not** proof of the pinned source's behavior. Do not implement against newer internals without first checking the pinned checkout and recording the version delta.

## Newer-upstream observations (c700d85...)

The following source paths and behaviors were visible in the newer upstream snapshot:

- `tools/registry.py`: central tool registry; tool modules self-register; registry owns schema, handler, toolset, availability checks, timeouts and dispatch metadata.
- `model_tools.py`: thin orchestration layer over registry; exposes tool definitions and `handle_function_call()`; tool discovery includes built-ins and plugins, while MCP discovery is performed by entry points because it can block.
- `tools/context.py`: documents a common authorization point in `agent.tool_executor._dispatch_authorized_once` for sequential, concurrent and batched calls. It also describes lower-level execution primitives that independently guard callers outside the Agent Loop, including `ToolRegistry.dispatch`, inline executor, connector dispatch, MCP bridge and plugin `dispatch_tool`.
- `hermes_cli/plugins_context.py`: plugin-facing `ctx.dispatch_tool` delegates to the tool registry.
- `agent/tool_dispatch_helpers.py`: parallelism classification, effect-capable tool classification, MCP parallel-safety and path-overlap scheduling helpers.
- `agent/delegation_registry.py` and `agent/subagent_lifecycle.py`: delegation provider selection and a public subagent lifecycle contract with parent/session correlation, independent child handles, states, cancellation, result metadata and resource lifecycle.
- `gateway/stream_dispatch.py`: gateway stream events route tool-call chunks through the gateway's tool dispatch machinery.

These observations suggest that the future integration should not patch only `model_tools.handle_function_call`: it must account for direct registry callers and auxiliary execution paths. The Agent Loop's one-time authorization hook and the lower-level execution primitives are both important audit targets.

## Required pinned-version comparison

Before code changes:

1. Materialize/checkout the AetherOS submodule at the exact gitlink SHA recorded in `UPSTREAM.md`.
2. Verify whether `agent.tool_executor._dispatch_authorized_once` exists in that version and inspect every caller.
3. Inspect `tools.registry.ToolRegistry.dispatch`, inline executor dispatch, connector dispatch, MCP bridge and plugin `ctx.dispatch_tool`.
4. Determine whether gateway, CLI, cron and ACP all converge on the same guarded dispatch or have bypasses.
5. Inspect child-agent launch and context propagation to determine whether AetherOS identity/Permit can be injected without unsafe monkey-patching.
6. Compare the pinned source against newer upstream and decide whether a reviewed Hermes submodule update is needed. Never silently move the pin.

## Source links

- [Newer upstream tool registry](https://github.com/NousResearch/hermes-agent/blob/c700d85c43541e6193a042262a98867c6c7c2d16/tools/registry.py)
- [Newer upstream model-tools orchestration](https://github.com/NousResearch/hermes-agent/blob/c700d85c43541e6193a042262a98867c6c7c2d16/model_tools.py)
- [Newer upstream tool context and execution-boundary notes](https://github.com/NousResearch/hermes-agent/blob/c700d85c43541e6193a042262a98867c6c7c2d16/tools/context.py)
- [Newer upstream plugin context](https://github.com/NousResearch/hermes-agent/blob/c700d85c43541e6193a042262a98867c6c7c2d16/hermes_cli/plugins_context.py)
- [Newer upstream dispatch helpers](https://github.com/NousResearch/hermes-agent/blob/c700d85c43541e6193a042262a98867c6c7c2d16/agent/tool_dispatch_helpers.py)
- [Newer upstream delegation lifecycle](https://github.com/NousResearch/hermes-agent/blob/c700d85c43541e6193a042262a98867c6c7c2d16/agent/subagent_lifecycle.py)

## Decision

Keep the AetherOS toolsets disabled. The correct next step is a pinned-source audit and version-delta report, followed by a narrow adapter proof-of-concept and bypass tests. Do not claim "all Hermes dispatch paths are covered" until the exact pinned checkout has been audited.
