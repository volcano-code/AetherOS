# AetherOS

**The Self-Evolving Personal Super Agent**

AetherOS is a Personal Agent control plane built around Hermes Agent as its sole execution runtime. It adds durable cross-session task orchestration, evidence-first external-effect governance, versioned Harness management, and controlled cross-task Playbook improvement.

> Status: Phase 1.2.5 adds durable workspace worker ownership, renewable leases and write-boundary fencing. Pending reviews still reopen across fresh processes; interrupted executions can now be fenced and inspected without replay. UNKNOWN effects require explicit operator evidence for reconciliation. Real pinned-Hermes probes exercise heartbeats, lost acknowledgements and stale-worker rejection. This remains a trusted-host, local POSIX control plane: no OS sandbox, artifact encryption, authenticated approval UI or model-generated proposals; default model-visible tools stay disabled.

## Frozen project decisions

- Base runtime: Hermes Agent (the only Agent Runtime).
- Upstream reference: NousResearch/hermes-agent, pinned at f7e2898aaefc8f967dbf7345e3999a65672fe60e.
- Scope: Full.
- RSI mode: controlled Harness/Playbook optimization only.
- Agnes Harness: architectural reference only; no Agnes source, package, or runtime is imported.
- Architecture: extension-first; preserve Hermes prompt-cache, plugin, tool, and profile-isolation invariants.

## Core architecture

- Event Ledger: append-only task/effect streams, sequence checks, SHA-256 hash chain, deterministic replay, and task projections.
- Effect Kernel: durable intent, action-bound one-shot permit, dispatch-started, settlement, UNKNOWN outcome, and explicit reconciliation. Unknown effects are never automatically replayed.
- Capability Governance: exact-manifest-digest trust and session version pins. Declarations are not an OS sandbox.
- Two-level RSI: session-scoped learning and cross-task declarative Playbook candidates requiring independent evaluation and human promotion.
- Hermes Adapter: a narrow integration boundary; AetherOS does not reimplement Hermes' Agent Loop or duplicate its conversation store.

## Repository layout

- aetheros/ledger: event records, SQLite store, integrity verification, replay, and projections.
- aetheros/effects: Effect Sandwich state machine, host-bound dispatch gateway, and one-shot permits.
- aetheros/capabilities: capability manifests, exact-digest trust, and session pins.
- aetheros/tasks: task domain state transitions, workspace review and recovery.
- aetheros/tasks/workspace_review_store.py: private, content-digested review artifact persistence.
- aetheros/tasks/workspace_recovery.py: restoration of exact WAITING_APPROVAL reviews and owner decisions.
- aetheros/tasks/workspace_lease.py: durable worker ownership, heartbeat and monotonic workspace epochs.
- aetheros/tasks/workspace_execution_recovery.py: fencing, observation and explicit reconciliation of interrupted executions.
- aetheros/workspaces/fencing.py: private permanent revocation gates checked at the actual file-write boundary.
- aetheros/harness: immutable, content-addressed Harness specifications.
- aetheros/rsi: baseline promotion gates and two-level Playbook evolution.
- aetheros/security: action-digest-bound approval contract.
- aetheros/integrations/hermes: isolated AIAgent subprocess adapter and narrow registry handler gateway.
- aetheros/workspaces: revision-checked replacement of explicitly allowed existing text files.
- tests: deterministic, network-free contract and failure-path tests.

## Development

Python 3.12+; current AetherOS control-plane contracts use the standard library. Development is cloud-first: GitHub Actions runs the Python matrix, static checks, package build, dependency audit, license inventory, and SBOM generation. See [Cloud Development](docs/CLOUD_DEVELOPMENT.md) and [Release Gates](docs/RELEASE_GATES.md).

The pinned Hermes runtime targets Python 3.14 in its own environment. CI tests
the real registry seam separately on 3.14 with its minimal import dependency;
this does not run the complete Hermes runtime or upstream suite.

~~~bash
python -m compileall -q aetheros
python -m unittest discover -s tests -v
~~~

## Repository relationship

Hermes is pinned as a Git submodule at vendor/hermes; clone with --recurse-submodules. The submodule retains its upstream Git history and MIT license. AetherOS original files remain separately licensed. See UPSTREAM.md, docs/HERMES_INTEGRATION.md, and THIRD_PARTY_NOTICES.md.

## Phase implementation notes

- [Phase 1.2.1: governed Hermes registry dispatch](docs/PHASE_1_2_1_DISPATCH_IMPLEMENTATION.md)
- [Phase 1.2.2: reviewed workspace worker](docs/PHASE_1_2_2_WORKSPACE_WORKER.md)
- [Phase 1.2.3: initial workspace review persistence](docs/PHASE_1_2_3_WORKSPACE_REVIEW_RECOVERY.md)
- [Phase 1.2.4: transactional workspace review workflow](docs/PHASE_1_2_4_DURABLE_WORKSPACE_WORKFLOW.md)
- [Phase 1.2.5: worker ownership, fencing and reconciliation](docs/PHASE_1_2_5_WORKER_OWNERSHIP.md)

## Cloud CI artifacts

Each CI run publishes Python distributions and compliance reports, including the declared runtime dependency manifest, environment license inventory, dependency audit, and CycloneDX SBOM. See [CI Artifacts](docs/CI_ARTIFACTS.md).

## Architecture and roadmap

- Architecture: docs/ARCHITECTURE.md
- Architecture decisions: docs/adr/
- Roadmap: ROADMAP.md
- Phase 0 gates: docs/PHASE_0.md
- Security model: SECURITY.md
