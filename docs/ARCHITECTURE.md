# AetherOS architecture

## Product boundary

Hermes remains the only Agent Runtime: model interaction, native Agent Loop, tool execution, native Skills/MCP integration, memory provider interfaces, gateway, and existing execution backends.

AetherOS is the cross-session Personal Agent control plane. Its current implementation governs reviewed software edits, tests and delivery, with versioned Harness and effect/task facts. Broader specialist orchestration and controlled cross-task evaluation are planned responsibilities. It does not implement a second model/tool loop.

| Layer | Responsibility | Current boundary |
| --- | --- | --- |
| Web / API | Present review content and accept authenticated owner decisions. | The Phase 1.5 approval workbench is implemented; general task intake and automation entry points remain planned. |
| AetherOS control plane | Own cross-session tasks, Harness policy and cross-task evaluation. | Reviewed edit/test/delivery services are implemented; the broader specialist, memory and Playbook product remains staged work. |
| Evidence & Effect Kernel | Persist intent, exact approval, one-shot execution authority, settlement and observations. | Original service decisions and HTTP authentication receipts commit atomically; recording a decision never dispatches an operation. |
| Integration adapters | Connect admitted execution paths to the sole runtime and bounded external services. | Pinned Hermes registry worker, fixed Docker tests and create-only GitHub delivery have explicit contracts. |
| Hermes Agent Runtime | Own model interaction, Agent Loop, native tool/Skill/MCP interfaces and session internals. | The complete model-visible tool surface remains gated while its dispatch paths are audited. |

## State ownership

| State | Authority |
|---|---|
| Conversation messages, model/tool loop, Hermes session internals | Hermes |
| AetherOS task lifecycle and cross-agent orchestration facts | AetherOS Event Ledger |
| External effect intent, permit consumption, settlement, reconciliation | AetherOS Event Ledger |
| Current task status and UI timelines | Rebuildable projections of the AetherOS ledger |
| Approval credential admission, validity and revocation | AetherOS Event Ledger, bound to a private immutable verifier artifact |
| HTTP approval attribution and owner decision | Original domain decision and authenticated receipt in one guarded Ledger batch |
| Owner-visible review content | Original service review artifacts, referenced by an immutable host-admitted catalog |
| Harness specification and version digest | AetherOS Harness Registry |
| Capability review and session pin | AetherOS Event Ledger and private immutable manifest artifacts; explicit legacy in-memory registry remains available |
| Session-local learning | Session-scoped learning records |
| Global Playbook release | Human-approved, evaluation-bound release record |

Do not duplicate raw Hermes conversation transcripts into the AetherOS ledger. Store the Hermes session identifier and bounded references needed for task-level correlation.

## Evidence & Effect Kernel

### Event Ledger

The initial SQLite store is append-only through its API and keeps per-stream sequence numbers and a SHA-256 previous-hash chain. AetherOS task state and effect state are reconstructed from verified events. The current canonical JSON profile is deterministic for supported values but is not a complete RFC 8785 implementation. Local hash-chain verification is tamper-evidence, not protection against an attacker who can rewrite the entire database.

### Effect lifecycle

A durable intent precedes approval and dispatch. A one-shot permit is bound to an exact effect ID and action digest. The dispatch-started event consumes the permit before the external call. A timeout/disconnect after dispatch-started becomes UNKNOWN; the runtime must reconcile rather than automatically replay. This is not a universal exactly-once guarantee.

### Authenticated approval boundary

The [Phase 1.5 workbench](PHASE_1_5_AUTHENTICATED_APPROVALS.md) is an owner-facing
entry point to the existing workspace, test and GitHub review services. The host
registers already prepared reviews and provisions short-lived opaque credentials.
Authentication derives the owner from the credential; a browser-supplied owner,
artifact path or replacement proposal cannot acquire authority. Complete private
content is loaded only after the catalog's owner binding has been checked.

Each service exposes an immutable `DecisionWritePlan` for its original decision.
The Inbox adds an authentication receipt and commits both in one Ledger batch,
guarded by the credential, catalog, review and original source stream heads.
Admission checks the earlier credential/action expiry after the database write
lock has been acquired. Exact repeated decisions return the original receipt;
conflicts and changed authority are rejected. An interrupted HTTP response may
leave a committed decision, so recovery reads the receipt without blind retry.

The ASGI application and packaged UI expose review reading and approve/deny
only. They cannot prepare tasks, grant capabilities, issue execution permits or
invoke workers/providers. A separate trusted host executes under the existing
capability, source freshness and one-shot gates. Internal Python approval values
remain trusted-host inputs; adding HTTP authentication does not authenticate
every possible host entry point or retroactively authenticate earlier fixtures.

Credential verifiers and complete review content remain in private artifacts
outside editable workspaces. The Ledger stores bounded identities, validity,
digests, revocation and decision references. Encryption, retention, enterprise
identity federation and production perimeter deployment remain separate work.

### Capability governance

Capability manifests describe requested access. Trust is bound to an exact manifest digest; sessions pin the reviewed version. A changed digest requires review and explicit migration. These declarations do not create OS sandbox isolation and must be backed by Hermes authorization and a real execution boundary.

The [durable implementation](PHASE_1_6_DURABLE_CAPABILITY_ADMISSION.md) stores
owner-scoped trust and pin generations in the Ledger and complete manifests in
private immutable artifacts. Its snapshot supplies both an action binding and
stream-head guards. Workspace and narrow registry transitions include those
heads in their existing atomic admission transaction. Restart reads authority
without recreating it; identical-manifest regrants and migration back to an old
version cannot revive an earlier action.

Admission and execution ownership have different lifetimes. Revocation that
commits before permit consumption blocks new dispatch. After consumption, the
effect is in flight; its settlement or UNKNOWN record remains writable under
the ownership guard. The separate workspace fencing protocol governs actual
cooperative file-write exclusion. Capability administration remains a trusted
host API, while the approval workbench authenticates exact action decisions.

### Two-level RSI

Session learning stays local to its source session. Cross-task Playbook candidates require evidence from multiple sessions/tasks and an evaluation bound to exact candidate/baseline/benchmark/OOD/model/budget identities. A candidate is only eligible for promotion after task-success, safety, OOD, sample-size, and human-approval gates.

## Architectural rules

1. Hermes is the sole Agent Runtime. Do not reimplement or replace its Agent Loop.
2. Use Hermes public APIs, plugins, Skills, and provider interfaces before changing upstream core.
3. Preserve prompt-cache invariants: do not mutate a live conversation's system prompt, tool surface, or historical context.
4. AetherOS task/effect facts have one authority: the Event Ledger. UI and task state are projections.
5. External effects are never blindly retried after an unknown outcome.
6. Capability declarations are not a sandbox; enforce permissions at the actual runtime boundary.
7. RSI candidates are declarative data, isolated during evaluation, and require human promotion.
8. Reproducibility requires recording model route, Harness digest, task/benchmark/OOD dataset versions, budget profile, and result digests.
9. Keep secrets and raw sensitive payloads out of the event ledger and traces.

## Current implementation boundary

The initial Phase 0.3 contracts established the SQLite event store, task/effect
projections, one-shot permits, capability version contracts and declarative
Playbook promotion gates. Later phases preserve those authorities while adding
the following implemented paths:

| Area | Implemented scope | Evidence and remaining boundary |
| --- | --- | --- |
| Hermes integration | Public AIAgent subprocess adapter plus a narrow governed synchronous registry worker. | Task/execution/session/Harness correlation, real registry dispatch and workspace recovery are covered by [Phase 1.2.1](PHASE_1_2_1_DISPATCH_IMPLEMENTATION.md) through [Phase 1.2.5](PHASE_1_2_5_WORKER_OWNERSHIP.md). Broader model-visible paths remain disabled. |
| Isolated tests | Separately approved, allowlisted snapshots and a fixed unittest profile in inspected Linux Docker containment. | [Phase 1.3](PHASE_1_3_ISOLATED_TEST_EXECUTION.md) verifies the actual backend. This is not a sandbox for arbitrary Hermes tools or hostile same-UID host code. |
| GitHub delivery | Read-only Issue provenance, exact tested-source binding and separately approved create-only draft PRs. | [Phase 1.4.1](PHASE_1_4_1_ISSUE_LINKED_DELIVERY.md) preserves actual PR #15 publication, its original observer failure and the successful independent read-only match. |
| Authenticated approvals | Opaque credential lifecycle, owner-scoped catalog/API/UI, complete review display and atomic original-decision/authentication receipts. | [Phase 1.5](PHASE_1_5_AUTHENTICATED_APPROVALS.md) records the current verification scope. General account management, SSO/MFA and public production deployment are not implemented. |
| Durable capabilities | Owner-scoped exact-manifest grants, revocation, session pin generations, explicit migration and guarded workspace/registry admission. | [Phase 1.6](PHASE_1_6_DURABLE_CAPABILITY_ADMISSION.md) covers existing registry consumers. Test/GitHub policies remain independent, and capability administration is trusted-host-only. |

Capability trust and session pins can now be persisted independently of the
approval credential system; the legacy in-memory registry remains available.
Model-generated proposals, complete Hermes dispatch admission, memory and Skills
governance, broader multi-agent orchestration and a live RSI evaluation worker
remain gated or planned. Private artifact encryption and operational retention
are also pending. The workbench's decision record is neither an execution result
nor evidence of autonomous model task performance.

## Deferred decisions

- Temporal vs. Hermes-native persistence orchestration: benchmark the integration before selecting.
- Graphiti/Neo4j: add only if relational/temporal memory tests show a measurable need.
- A2A: add after the internal Agent Registry and task contract are stable.
- Computer Use: Playwright/DOM first; visual fallback only for unsupported interfaces.
- External ledger anchoring/signatures: consider only when a threat model requires tamper evidence beyond local hash-chain verification.

## Next bounded model-proposal path — planned

The [2026-12 delivery plan](DELIVERY_PLAN_2026_12.md) keeps Hermes as the sole
model runtime. A trusted host supplies a revision-bound Issue/context snapshot
and explicit budget to an admitted AIAgent process. Hermes returns an untrusted
structured proposal; AetherOS validates it before preparing the existing exact
workspace review. The proposal does not select its owner, credentials, provider
endpoint, capability policy or permit, and it cannot write the target workspace.

The existing workspace worker, isolated test service and GitHub service remain
the execution paths after their own approvals. A bounded repair is a new
proposal using permitted development-test feedback, with new reviews for changed
actions. This task-level orchestration does not duplicate Hermes conversations
or introduce a second model/tool runtime. Held-out oracle feedback cannot enter
the repair context.

The initial proposal slice can retain an empty model-visible toolset. Admission
still requires exact-version inspection and observation of AIAgent imports,
plugin discovery, configuration, environment inheritance, auxiliary model calls,
shutdown and timeout behavior. A private runtime home and a minimal environment
are requirements to implement, not protections already provided by the current
adapter. The existing Docker test boundary does not contain the model process.
The proposal process needs its own verified execution and provider-egress
boundary before a live run.

Model/provider/context/budget and usage references will be added to the current
task/execution/session/Harness correlation. Raw prompts, private source and
credentials stay out of public traces. The future task API will authenticate
intake and orchestration commands separately from the existing decision-only
approval API; approval persistence still will not implicitly execute an action.

Hermes upgrades follow
[ADR 0006](adr/0006-evidence-led-runtime-evolution.md). Upstream auto-resume,
plugin discovery or cache keep-alives cannot confer AetherOS dispatch authority,
repeat an UNKNOWN effect or silently exceed the admitted provider budget.
