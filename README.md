# AetherOS

**The Self-Evolving Personal Super Agent**

AetherOS is a Personal Agent control plane built around Hermes Agent as its sole execution runtime. It adds durable cross-session task orchestration, evidence-first external-effect governance, versioned Harness management, and controlled cross-task Playbook improvement.

> Status: Phase 1.4.1 adds read-only GitHub Issue intake and an immutable source association to the reviewed edit → isolated tests → approved draft-PR workflow. The host supplies the owner, goal and Harness; Issue text remains private untrusted data. Delivery binds the exact Issue snapshot, repository, tested files, parent/tree/commit and PR text, with current-source checks before every mutation. Implementation `5439f2c` passed both eight-job Cloud CI runs. The separate live acceptance reproduced the real Harness bug, applied the Hermes edit, passed Docker regressions and created the Git objects/new branch; GitHub rejected PR creation with HTTP 403. Its final state remains **UNKNOWN**, and live PR creation is still unvalidated. [Recorded evidence](docs/PHASE_1_4_1_ISSUE_LINKED_DELIVERY.md#actual-run-evidence). Host-prepared proposals and receipts are not an authenticated UI or model-generated plan. Model-visible tools, artifact encryption and lifecycle retention remain pending.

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
- aetheros/tasks/test_execution.py: independent test approval, one-shot execution and durable result references.
- aetheros/tasks/github_delivery.py: separate draft-PR approval, tested-file binding, one-shot delivery and read-only observations.
- aetheros/tasks/github_issue.py: atomic task/Issue association, offline source readback and current-source verification.
- aetheros/integrations/github/issues.py: bounded read-only snapshots pinned to the exact repository and Issue identities.
- aetheros/delivery: private immutable delivery review and result artifacts.
- aetheros/testing: immutable source snapshots, restricted Docker unittest execution and private evidence.
- aetheros/workspaces/fencing.py: private permanent revocation gates checked at the actual file-write boundary.
- aetheros/harness: immutable, content-addressed Harness specifications.
- aetheros/rsi: baseline promotion gates and two-level Playbook evolution.
- aetheros/security: action-digest-bound approval contract.
- aetheros/integrations/hermes: isolated AIAgent subprocess adapter and narrow registry handler gateway.
- aetheros/integrations/github: fixed-repository HTTPS reads and create-only draft-PR delivery, without write retries.
- aetheros/workspaces: revision-checked replacement of explicitly allowed existing text files.
- tests: deterministic, network-free contract and failure-path tests.

## Development

Python 3.12+; current AetherOS control-plane contracts use the standard library. Development is cloud-first: GitHub Actions runs the Python matrix, static checks, package build, dependency audit, license inventory, and SBOM generation. See [Cloud Development](docs/CLOUD_DEVELOPMENT.md) and [Release Gates](docs/RELEASE_GATES.md).

The pinned Hermes runtime targets Python 3.14 in its own environment. CI tests
the real registry seam separately on 3.14 with its minimal import dependency;
this does not run the complete Hermes runtime or upstream suite.

The separate Linux Docker CI job exercises real containment, time/output limits,
and reviewed edit-to-test evidence. It requires cgroup v2 and default seccomp;
absence of the backend fails the probe. There is no unsandboxed test fallback.

The standard delivery probe has 20 checks: read-only Issue intake, an actual
pinned-Hermes edit and actual Docker tests, followed by explicitly simulated
GitHub writes backed by independent Git objects. Its stale-Issue check sends no
mutation, and a fresh process reads the original source/results offline.
Another CI job runs five production HTTPS checks with nine GET requests,
including Issue #13, using only Contents/Issues read permissions. Both the
[push run](https://github.com/volcano-code/AetherOS/actions/runs/47494865356)
and [PR run](https://github.com/volcano-code/AetherOS/actions/runs/47494891956)
passed all eight jobs: 566 contracts on each Python version, Hermes checks
12/11/9/12, Docker's five scenarios/24 checks, delivery's 20 checks and HTTPS's
five checks/nine GETs/zero writes.
Contract fixtures require the `git` executable; product GitHub object hashing
uses the Python standard library and does not invoke Git or a shell.

The separate [live acceptance run](https://github.com/volcano-code/AetherOS/actions/runs/47495055861)
used an owner-reviewed manifest and a newly created launch branch. Its prepared
baseline preserved the affected Harness file from `7079d3f` and included eight
regression tests. Actual Docker reproduced the defect; the real Hermes worker
applied only `aetheros/harness/schema.py`; the same eight tests then passed in
Docker. Both test containers were confirmed terminated and removed. The five
production POST responses were **201, 201, 201, 201, 403**. The new branch remains,
no matching PR was observed, and read-only observation retained UNKNOWN.
The [sanitized report](docs/evidence/phase1-4-1-live-acceptance.json) records the
partial attempt. Repository/organization permission policy is a suspected
cause of the 403, not a verified setting value. The old attempt is not rerun;
settings, credentials and remote objects are not automatically changed.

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
- [Phase 1.3: isolated test execution and exact-revision evidence](docs/PHASE_1_3_ISOLATED_TEST_EXECUTION.md)
- [Phase 1.4: governed GitHub draft-PR delivery](docs/PHASE_1_4_GITHUB_DELIVERY.md)
- [Phase 1.4.1: Issue-linked delivery and one-shot live acceptance](docs/PHASE_1_4_1_ISSUE_LINKED_DELIVERY.md)

## Cloud CI artifacts

Each CI run publishes Python distributions and compliance reports, including the declared runtime dependency manifest, environment license inventory, dependency audit, and CycloneDX SBOM. See [CI Artifacts](docs/CI_ARTIFACTS.md).

## Architecture and roadmap

- Architecture: docs/ARCHITECTURE.md
- Architecture decisions: docs/adr/
- Roadmap: ROADMAP.md
- Phase 0 gates: docs/PHASE_0.md
- Security model: SECURITY.md
