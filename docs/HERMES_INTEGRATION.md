# Hermes runtime integration

## Pinned source

AetherOS tracks Hermes as a Git submodule at:

- URL: https://github.com/NousResearch/hermes-agent.git
- Path: vendor/hermes
- Commit: f7e2898aaefc8f967dbf7345e3999a65672fe60e

The gitlink pins an exact upstream commit and preserves the upstream repository's Git history independently. This is intentionally not a copied source snapshot and does not create a GitHub Fork relationship.

## Runtime ownership

Hermes is the only Agent Runtime. It owns model interaction, the native Agent Loop, tool execution semantics, conversation/session persistence, native Skills/MCP integration, and its existing execution backends.

AetherOS must not create a second model/tool loop or copy Hermes transcripts into a competing conversation store. The Hermes adapter will correlate an AetherOS task/execution ID with the Hermes session ID.

AetherOS owns cross-session orchestration facts and external-effect governance:
- task lifecycle and agent delegation events;
- Harness and benchmark version identities;
- external effect intent, permit consumption, settlement, and reconciliation;
- cross-task Playbook evaluation and promotion records.

The AetherOS Event Ledger is not a replacement for Hermes session persistence. It stores task/effect facts and references to Hermes sessions.

## Clone

~~~bash
git clone --recurse-submodules https://github.com/volcano-code/AetherOS.git
cd AetherOS
git submodule status
~~~

For an existing clone:

~~~bash
git submodule update --init --recursive
~~~

## Update policy

Do not run git submodule update --remote in routine development. Update the pinned SHA only in a reviewed upstream-sync change after recording:

1. Previous and new Hermes commits.
2. Relevant upstream changelog and migration notes.
3. Upstream checks and AetherOS integration tests.
4. License/SBOM changes.

The [2026-12-11 runtime decision](adr/0006-evidence-led-runtime-evolution.md)
records upstream v1.0.2 as a compatibility candidate and retains the current
gitlink. Phase 1.7a must admit the complete proposal-process startup, configuration,
provider and shutdown path, not only the existing narrow registry import.
Upstream release activity is not AetherOS compatibility or integration evidence.

## Phase 1 adapter

AetherOS invokes the public `run_agent.AIAgent` facade in an isolated child process using a separately provisioned compatible Hermes interpreter (Python 3.14 for this pin). The child calls `AIAgent.run_conversation(..., task_id=execution_id)` and emits a small JSON event protocol containing the Hermes session ID and terminal response. Hermes stdout is redirected away from the protocol stream.

The first integration deliberately passes `enabled_toolsets=[]`, `skip_memory=True`, `skip_context_files=True`, and `skip_background_review=True`. No model-visible tools are exposed until the required dispatch boundaries are governed. These flags do not sandbox imports, plugins or every non-tool host feature. Model routing is selected from an operator-configured allowlist, not from arbitrary Harness input.

See [Phase 1](PHASE_1.md) for the legacy loopback fixture and [Phase 1.7a](PHASE_1_7A_MODEL_ADMISSION.md) for the isolated proposal path.

## Phase 0 validation

The pinned commit is a source provenance pin. AetherOS CI verifies the gitlink metadata, runs deterministic adapter tests against a fake Hermes checkout, and runs a separate offline probe of the real pinned registry on Python 3.14. The Docker job separately builds the core AIAgent runtime for the offline proposal probe. The full upstream test suite and live provider acceptance remain separate.

See the [registry implementation](PHASE_1_2_1_DISPATCH_IMPLEMENTATION.md) and
[source audit](HERMES_DISPATCH_UPSTREAM_NOTES.md) for the current supported
boundary and confirmed bypasses.
