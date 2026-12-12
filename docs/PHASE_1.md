# Phase 1 — Hermes integration and ledger-backed task orchestration

## Goal

Run one real Hermes AIAgent turn through the AetherOS control plane, with task identity, execution identity, Hermes session identity, and immutable Harness digest correlated in the Event Ledger.

## Implemented in this phase-1 slice

- A subprocess adapter around the pinned Hermes public `run_agent.AIAgent` facade.
- A dedicated child worker using the configured Hermes Python interpreter and Hermes checkout.
- Operator-approved model-route allowlisting; a Harness cannot introduce arbitrary providers/models.
- Model-visible tools are intentionally disabled (`enabled_toolsets=[]`) until all required execution boundaries are governed. Empty toolsets do not sandbox imports or non-tool host features.
- Hermes memory and context-file loading are disabled in this first controlled smoke path; Personal Memory integration is a later phase.
- A ledger-backed TaskOrchestrator that persists task creation, planning/running/completion/failure, execution start, Hermes session start, and terminal execution facts.
- Recovery of host-confirmed orphaned RUNNING tasks as UNKNOWN/FAILED; no automatic replay. Stop or fence the old worker before calling `recover_incomplete_task(..., orphan_confirmed=True)`.
- A deterministic fake-Hermes subprocess test, requiring no model credentials or network access.
- A legacy local smoke with a loopback fixture. It cannot certify live provider admission.

## Runtime architecture

~~~text
AetherOS TaskOrchestrator
        |
        | task_id / execution_id / user_id / Harness digest
        v
HermesRuntimeAdapter (async subprocess boundary)
        |
        | configured Hermes Python + pinned Hermes checkout
        v
worker.py
        |
        | public run_agent.AIAgent facade
        v
AIAgent.run_conversation(...)
        |
        +---- session_started event ----> AetherOS Event Ledger
        |
        +---- terminal result ----------> AetherOS Event Ledger
~~~

Hermes remains the only Agent Runtime. AetherOS does not implement an LLM loop or copy Hermes conversation transcripts. The ledger stores task/effect facts, the Hermes session ID, the Harness digest, and a response digest—not the raw assistant transcript.

## Configuration

Construct `HermesRuntimeConfig` with:

- `hermes_root`: path to the checked-out `vendor/hermes` directory.
- `python_executable`: interpreter from the separately provisioned Hermes environment (Python 3.14 for the current pin, independent of the AetherOS virtualenv).
- `hermes_home`: optional existing parent for disposable profiles. Each invocation creates a private home and cleans it up on return.
- `model_routes`: required allowlist mapping Harness route names to `ModelRoute(provider, model, base_url)`. This trusted local adapter accepts only explicit `http://127.0.0.1:<port>/v1` routes.
- `timeout_seconds`, `max_iterations` and `max_tokens`: process deadline and requested Hermes limits. Hermes iterations cannot enforce a provider budget.

The child receives a minimal environment and a placeholder API key. The adapter rejects a checkout with a project `.env`. Use trusted fixtures and interpreters only. The subprocess still has host filesystem and network access.

## Local deterministic tests

~~~bash
python -m compileall -q aetheros scripts/aetheros_hermes_smoke.py
python -m unittest discover -s tests -v
~~~

These tests use a fake Hermes checkout and do not call a live model.

## Legacy local smoke

Prepare a trusted local Chat Completions fixture returning `AETHEROS_HERMES_OK` on the selected port. Keep this path separate from proposal acceptance. It has no provider spending guard or network sandbox.

~~~bash
export AETHEROS_HERMES_ROOT="$PWD/vendor/hermes"
export AETHEROS_HERMES_PYTHON="/path/to/hermes/pm/environment/bin/python"
export AETHEROS_HERMES_PROVIDER="custom"
export AETHEROS_HERMES_MODEL="fixture-model"
export AETHEROS_HERMES_BASE_URL="http://127.0.0.1:8080/v1"

python scripts/aetheros_hermes_smoke.py
~~~

The smoke uses a fixed synthetic prompt, checks the exact response, and prints task and execution IDs and a response digest. No response body is printed.

## Safety and current limitations

- No Hermes toolsets are exposed to the model in this phase-1 slice. This is deliberate; live tool execution must wait until the Effect Kernel wraps the actual dispatch boundary.
- The adapter uses a subprocess so Hermes' dependencies, module namespace, and lifecycle are isolated from the AetherOS API process.
- A timeout, protocol error, interrupted turn or failed cleanup is recorded as UNKNOWN and never retried automatically. POSIX group cleanup covers descendants that retain that group. A process that creates a new session can escape this boundary.
- AetherOS records the response digest, not the raw response body, in the ledger.
- The local Event Ledger remains tamper-evident, not tamper-proof.
- GitHub CI runs fake-runtime contracts and a separate real pinned-registry probe. Full upstream tests and live provider smoke remain separate acceptance steps in a compatible Hermes environment; the user's profile, hardware and local permissions require later workstation acceptance.
