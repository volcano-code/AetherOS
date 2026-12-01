# Phase 1.2.1 — executable registry dispatch slice

## Delivered boundary

`aetheros/effects/gateway.py` adds an internal host API over `EffectCoordinator`.
`aetheros/integrations/hermes/registry_gateway.py` binds that API inside the
handler of an explicitly reviewed Hermes registry tool. The upstream gitlink
and source remain unchanged. The default subprocess worker still uses
`enabled_toolsets=[]`; this increment does not enable tools in an Agent turn.

The supported scope is deliberately specific: an eager synchronous
`aetheros_*` tool in the host-owned `aetheros` toolset, with a static schema,
an explicit non-mutating argument validator, and a reviewed outcome classifier.
Dynamic schemas, asynchronous handlers, hidden handler kwargs, native builtins,
inline tools, connectors, direct MCP calls and child-agent launch are excluded.
See the [pinned source audit](HERMES_DISPATCH_UPSTREAM_NOTES.md) for the reason
multiple execution adapters are needed.

## Host API and authority

The trusted host constructs `DispatchScope` from its own principal, approver,
task, execution, Hermes session, profile, Harness digest and origin. It reviews
and pins a `CapabilityManifest` before installing `HermesRegistryGateway`.
These objects are internal contracts. They do not authenticate an HTTP caller,
a plugin, or a human approval; an authenticated service remains future work.

The host then performs these operations:

1. `binding.prepare(arguments, expires_at=...)` validates and freezes the action,
   and persists intent. The digest binds the protocol version, effect/stream ID,
   all scope fields, tool name, schema and capability digests, exact arguments,
   and the UTC expiry.
2. An explicit `ApprovalRequest` decision must match that digest and the host's
   configured approver in both `user_id` and `decided_by`. Calling
   `gateway.issue_permit(action, approval)` records one permit.
3. `binding.dispatch(action, permit)` enters the actual Hermes registry. Its
   native argument-name checks run first; the wrapped handler rechecks the
   exact entry, schema, capability trust/pin, actual arguments and host grant.
4. The gateway commits `effect.dispatch_started` using compare-and-append
   **before** calling the original handler. Only the winning worker invokes it.
5. The reviewed classifier must return `Outcome.SUCCEEDED`, `Outcome.FAILED`
   or `Outcome.UNKNOWN`. A normal return or a JSON error string is not evidence
   of a definite external outcome. Known results are returned unchanged.

The argument validator must return `None` without modifying its input; it is a
tool-specific input contract, not a claim that Hermes provides complete JSON
Schema validation. The classifier may declare `FAILED` only with definite
failure evidence. Neither callable is supplied by model output.

Only bounded correlation metadata and action/result digests enter the effect
ledger. Raw arguments, raw results and arbitrary exception messages do not.
The digest uses AetherOS' deterministic JSON profile, not full RFC 8785/JCS.

## Failure, revocation and recovery

- Missing authority, expiry, changed arguments, different context, schema drift,
  replaced handler/entry, revoked capability review and changed session pin
  prevent the original handler from running.
- A direct registry call or direct wrapped-handler call without the host grant
  gets a stable denial. Closing the binding leaves that denial wrapper installed;
  it never restores an unguarded original handler.
- Handler/classifier exceptions, interruptions and unconfirmed results become
  `UNKNOWN`. The registry adapter returns a sanitized uncertainty envelope
  before Hermes can normalize the underlying exception.
- If settlement and UNKNOWN persistence both fail, the previously committed
  `DISPATCH_STARTED` remains non-replayable. After the old worker is stopped or
  fenced, the host can use `EffectCoordinator.mark_unknown` and explicit
  reconciliation. This increment adds no automatic recovery dispatcher.
- Expiry is checked at admission and again after durable permit consumption.
  It does not terminate a synchronous handler that is already running.
- The guarantee is at most one handler invocation **per consumed permit**, not
  universal exactly-once provider effects. A provider may apply an operation
  before a crash, or the worker may crash before making any operation.

Registry configuration is frozen by a trusted host before calls begin. These
checks do not isolate malicious Python that can mutate objects, capture an
original function, or call a remote API directly. Authenticated identities,
persistent capability admission, OS/backend sandboxing and budget enforcement
remain release gates.

## Related task reliability fixes

Task transitions now use the same verified event snapshot for state validation
and the compare-and-append hash. A second worker cannot refresh the hash while
keeping an obsolete transition decision. Recovery also checks its snapshot.

`recover_incomplete_task(task_id, orphan_confirmed=True)` requires the host to
have stopped or fenced the old worker. The flag records that precondition; it
does not implement a lease. A crash between `RUNNING` and `execution.started`
can now end as `FAILED` without inventing an execution or replaying the runtime.
Independent module imports are also tested to prevent circular-import failures
that previously depended on test import order.

## Reproduce the checks

Control-plane tests need Python 3.12+ and no Hermes/provider dependencies:

```bash
python -m compileall -q aetheros scripts
python -m unittest discover -s tests -v
```

The pinned registry probe uses the real upstream `ToolRegistry` and a synthetic
in-memory effect. It verifies the exact SHA and clean checkout before importing
Hermes, uses temporary profile/database state, and does not import `run_agent`
or `model_tools` or discover plugins/MCP servers:

```bash
bash scripts/verify_upstream_pin.sh
git submodule update --init --depth 1 vendor/hermes
# Use a separate Python 3.14 environment, matching the pinned runtime's target.
python -m pip install ruamel.yaml==0.18.16
python scripts/aetheros_hermes_dispatch_probe.py
```

The YAML package is required by the registry dispatch import chain, not by the
AetherOS control plane. CI runs the probe on Python 3.14 and uploads its JSON
report. Control-plane tests run separately on Python 3.12 and 3.13. Local seam
checks on other versions do not establish full Hermes runtime support.

Evidence lives in `tests/test_dispatch_gateway.py`,
`tests/test_hermes_registry_gateway.py`, `tests/test_phase1_orchestrator.py`, the
probe script, and the associated CI run. None of these checks count as the full
Hermes upstream suite, a real provider conversation, an external connector or
the complete [tool-enablement gate](PHASE_1_2_1_DISPATCH_COMPATIBILITY.md).
