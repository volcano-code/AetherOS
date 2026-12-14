# AetherOS Roadmap

## Project decisions

- Base runtime: NousResearch Hermes Agent (sole Agent Runtime).
- Long-term project scale: Full; near-term delivery is one bounded software-engineering application.
- RSI: controlled Harness and declarative Playbook optimization only.
- Product: Personal Super Agent with long-running tasks, memory, Skills, tools, dynamic specialist agents, and governed external actions.
- Agnes Harness: architectural reference for Event Ledger, Effect Sandwich, capability governance, version pinning, and two-level learning. No second runtime or Agnes code dependency.

## Delivery priority · 2026-12-13

[Phase 1.7b](docs/PHASE_1_7B_OFFLINE_REPAIR.md) exercises the offline two-round
workflow and three public development tasks. The pinned AIAgent and registry
worker, authenticated approvals, Docker runs and local Git objects are real.
Replies and remote publication are fixtures. [Phase 1.7a](docs/PHASE_1_7A_MODEL_ADMISSION.md)
still has an open provider gate. Keep the current Hermes pin.

The [Phase 1.9 offline workbench](docs/PHASE_1_9_OFFLINE_WORKBENCH.md)
now connects authenticated intake, progress, approvals, restart recovery and
local draft evidence. [Phase 1.8](docs/PHASE_1_8_BATCH_EVALUATION.md) now
covers ten public tasks and a separate ten-task private commitment. The
offline pair comparison exercises scripted responses. Real inference and
live product delivery require separate authorization and evidence.

[Phase 1.10](docs/PHASE_1_10_RETRIEVAL_MCP.md) compares four context strategies
on a separate cross-file corpus. The Hermes MCP experiment uses two read-only
tools in an isolated local image. The proposal worker still has no visible tools.

| Order | Milestone | Evidence required before claiming completion |
| --- | --- | --- |
| 1 | Phase 1.7a: runtime admission and upstream compatibility assessment | Exact-pin AIAgent startup audit, bounded provider configuration, real-provider smoke when authorized, and an explicit keep/upgrade decision |
| 2 | Phase 1.7b: bounded model-generated proposals and one repair round | Model-origin proposal, exact context/revision binding, separate approvals, real edit/tests and opt-in product delivery evidence |
| 3 | Phase 1.8: independent Agent evaluation | Versioned development/held-out tasks, protected oracle, complete attempt records, success/cost/latency and failure report |
| 4 | Phase 1.9: authenticated task application and observability | A user completes intake, proposal review, tests and draft-PR delivery; restart, denial, cancellation and UNKNOWN are visible |
| 5 | Phase 1.10: governed MCP and repository retrieval | Governed read-only tool calls and a measured retrieval baseline with source/version references |
| Later | Phases 2–8: wider Personal Agent capabilities | Each addition addresses an observed task failure or product need and passes an incremental evaluation |

Evaluation and observability apply from Phase 1.7 onward. Phases 0–1.6 retain
their historical evidence. Phases 2–8 describe the longer-term backlog.
The [delivery plan](docs/DELIVERY_PLAN_2026_12.md) defines scope, acceptance
artifacts, effort estimates and the immediate work queue. Runtime updates follow
[ADR 0006](docs/adr/0006-evidence-led-runtime-evolution.md).

## Implemented foundation and preserved historical gates

### Phase 0 — provenance and safe bootstrap
- Pin Hermes as a Git submodule and preserve its upstream license/history.
- Establish repository provenance, CI, architecture decisions, and deterministic contract tests.
- Run the Hermes upstream baseline in its own supported development environment.
- Complete selected dependency/SBOM/license audit.

### Phase 1 — Hermes integration and ledger-backed task core
- [x] Implement an isolated Hermes Runtime Adapter around the pinned public AIAgent facade.
- [x] Establish task ID, AetherOS execution ID, Hermes session ID, and Harness digest correlation.
- [x] Integrate the SQLite Event Ledger into task lifecycle.
- [x] Rebuild task state from verified event streams.
- [x] Add deterministic fake-Hermes subprocess tests and orphaned-task recovery.
- [ ] Run the explicit live Hermes smoke test in the user's configured Hermes environment.
- [ ] Record Hermes upstream baseline test results.
- [ ] Integrate the Effect Kernel into actual Hermes tool dispatch before enabling any model-visible tools.
- Do not duplicate Hermes transcript or model/tool loop.

### Phase 1.2.1 — Hermes dispatch compatibility and Effect Kernel wiring
- [x] Inspect pinned Hermes dispatch seams and publish source-backed bypass inventory.
- [x] Implement host-scoped gateway, immutable action identity, approval binding, durable one-shot permit and conservative settlement.
- [x] Wrap admitted synchronous aetheros registry handlers and probe the actual pinned registry.
- [x] Add failure/replay/concurrency tests and Python 3.14 registry CI.
- [ ] Audit every remaining CLI, gateway, cron, plugin, MCP, delegation, terminal, browser, Skills and memory path.
- [ ] Enforce policy through all required runtime boundary adapters.
- [ ] Connect authenticated full-runtime task execution and one low-risk external connector.
- [ ] Keep model-visible tools disabled until the dispatch compatibility exit criteria pass.

### Phase 1.2.2 — reviewed development workspace tool
- [x] Prepare a bounded text replacement and unified diff bound to task/Harness/worker/workspace identity.
- [x] Persist WAITING_APPROVAL and require an exact owner decision before worker launch.
- [x] Consume durable one-shot authority before a real pinned-Hermes registry child process starts.
- [x] Replace only explicitly allowlisted existing text files with revision/root checks and atomic replacement.
- [x] Handle denied, stale and uncertain changes without replay.
- [x] Add real pinned-registry workspace probe to Python 3.14 cloud CI.
- [x] Provision independent per-test snapshot workspaces and a defined Docker test boundary (Phase 1.3).
- [ ] Provision writable per-task development environments beyond the existing reviewed host edit path.
- [ ] Connect real Agent-generated proposals after full-runtime admission/exclusion gates pass.
- [x] Add bounded, separately approved test execution (Phase 1.3).
- [x] Implement separately reviewed product GitHub draft-PR delivery (Phase 1.4); live product creation was verified in the fresh 2026-12-07 attempt and a separate read-only observation (Phase 1.4.1).

### Phase 1.2.3 — durable review artifact and approval recovery
- [x] Persist exact review payloads outside the Event Ledger with content digest, size limit and private file permissions.
- [x] Bind artifact digest to task/effect/action identity in the append-only task stream.
- [x] Persist exact owner approve/deny decision as a task event and restore it after service restart.
- [x] Reconstruct the same proposal and preview after reopening the SQLite connection.
- [x] Reject artifact tampering, permission drift, missing references and changed host workspace identity.
- [x] Make persistence and review-state transitions intrinsic/transactional in WorkspaceTaskService (completed in Phase 1.2.4).
- [ ] Add encrypted artifact storage/key management and retention/deletion policy.
- [x] Add scoped RUNNING-task recovery using worker leases/fencing (Phase 1.2.5); never replay DISPATCH_STARTED or UNKNOWN.
- [x] Add an authenticated owner approval service/UI for existing host-prepared workspace, test and GitHub reviews (Phase 1.5). Recording a decision does not execute the action.
- [x] Persist capability trust/admission and session pins with explicit revocation and fresh-process recovery for existing workspace/registry consumers (Phase 1.6). Legacy in-memory admission remains explicit and separate.

### Phase 1.2.4 — transactional reviews and fresh-process recovery
- [x] Require a private review store in WorkspaceTaskService; persist before any preparation state changes.
- [x] Atomically commit task lifecycle, effect intent, exact artifact reference and WAITING_APPROVAL across guarded ledger streams.
- [x] Enforce one durable exact-request owner decision; atomically record decision and execution/cancellation claim.
- [x] Reopen with a new worker client, original workspace device/inode and independently admitted current capability policy.
- [x] Restrict restoration to WAITING_APPROVAL plus an unpermitted effect intent; reject stale/concurrent snapshots.
- [x] Harden artifact file types, ownership, permissions, directory identity, concurrent publication and crash durability.
- [x] Verify producer/consumer process restart with the real pinned Hermes registry worker in cloud CI.
- [x] Restore the original Ruff checks without E701/E702 exceptions.

### Phase 1.2.5 — in-flight worker ownership and reconciliation
- [x] Atomically claim task/owner/lease, renew bounded liveness deadlines and keep workspace epochs monotonic.
- [x] Fence the exact old worker at the file-replacement boundary before releasing or revoking ownership.
- [x] Guard permits, consumption, settlement and task terminal events against stale ownership snapshots.
- [x] Recover interrupted workspace executions by fencing and observing; keep UNKNOWN non-replayable.
- [x] Require explicit operator evidence to reconcile, preserving original execution history.
- [x] Verify real pinned-Hermes heartbeat, lost-ack fresh-process recovery and stale-worker rejection in CI.
- [x] Document retention constraints, encrypted-volume deployment prerequisites and protocol migration.
- [ ] Implement artifact encryption/key management and reviewed retention/garbage collection. These remain deployment work, not implemented cryptographic protection.

### Phase 1.3 — isolated test execution
- [x] Provision independent per-run snapshots of explicitly allowed task files, with strict file/size/identity checks.
- [x] Implement a defined local Linux Docker test boundary: read-only source/rootfs, no network, non-root, default seccomp and cgroup resource limits.
- [x] Admit the fixed Python unittest profile with host-supervised time and combined-output limits; no arbitrary command or host fallback.
- [x] Bind a separate exact owner approval and one-shot test permit to snapshot, Harness, image ID and backend policy.
- [x] Persist private test output before recording evidence digests, preserving original edit history and rejecting replay.
- [x] Restore unclaimed pending test reviews and read completed results in a fresh process without Docker execution.
- [x] Add real Docker containment/failure/limit probes and a real pinned-Hermes edit-to-test workflow to CI.
- [ ] Add independent host-crash cleanup/reconciliation, durable runtime-image admission and lifecycle retention.
- [ ] Add more test profiles and task benchmark coverage only after explicit policy review.

### Phase 1.4 — reviewed Issue-to-PR delivery
- [x] Add a fixed-repository GitHub HTTPS connector and create-only actions bound to numeric repository identity, parent, exact tree/commit, unique branch and draft PR text.
- [x] Require every tested file to match the proposed remote tree: reviewed before/after bytes for the one edited file, unchanged parent bytes for every other tested path.
- [x] Persist an exact private delivery review and a separate owner approval, with atomic one-shot claim and source/test/effect CAS guards.
- [x] Journal before/after all five create operations; preserve partial/UNKNOWN outcomes without retry, adoption, ref updates, merge or rollback deletion.
- [x] Restore unclaimed reviews and read historical results offline; record remote observations separately without rewriting UNKNOWN or granting a new attempt.
- [x] Add real-Git-backed provider fault tests and a pinned-Hermes → real Docker → simulated draft-PR integration probe.
- [x] Exercise the production HTTPS transport with real read-only GitHub API calls in CI; retain read-only workflow permissions.
- [x] Validate successful live product branch/PR creation in the provisioned repository. The fresh 2026-12-07 attempt created [draft PR #15](https://github.com/volcano-code/AetherOS/pull/15), with delivery `published` and effect `succeeded`; a separate corrected observer matched its exact plan with zero writes. The original acceptance report remains `failed` due to its later observation error, and the 2026-12-05 partial attempt remains UNKNOWN.
- [x] Add read-only Issue intake and immutable host-selected task association (Phase 1.4.1). Existing reviews gained an authenticated HTTP approval boundary in Phase 1.5; user-facing task intake and model-generated proposals remain separate gates.
- [ ] Add separately reviewed updates to existing PRs, remote branch protection/race controls, and explicit cleanup/reconciliation policy. Current delivery creates one new draft PR only.

### Phase 1.4.1 — Issue source binding and reproducible live acceptance

- [x] Read a bounded Issue snapshot using the production transport, pinned to repository name/numeric ID, Issue identity and exact URLs; reject PR-shaped Issue responses.
- [x] Save Issue title/body as private untrusted data, then atomically create the host-owned task and its immutable Issue binding in two genesis-CAS Ledger streams.
- [x] Bind Issue snapshot/artifact/stream digests, owner, explicit goal, Harness, repository and passed-test evidence into version 2 delivery reviews; retain version 1 unbound history compatibility.
- [x] Recheck the unchanged open Issue at preparation, before execution claim and before every GitHub mutation; refuse a missing source service rather than silently dropping an existing binding.
- [x] Restore approved reviews and read original Issue bindings and historical delivery evidence without provider I/O. Freshness reads do not rewrite the source or authorize a retry.
- [x] Add a deterministic PR provenance block containing the Issue URL, snapshot digest and test-evidence digest; keep original Issue text outside the PR and Ledger.
- [x] Fix Harness policy-key coercion that could silently merge distinct keys. Add eight regression tests for invalid/colliding keys, nested inputs, valid digest compatibility and deep immutability.
- [x] Extend the standard real-Hermes/Docker plus simulated-GitHub probe to 20 checks, and the read-only HTTPS probe to five checks/nine GETs including Issue #13.
- [x] Verify implementation `5439f2c` in [push CI](https://github.com/volcano-code/AetherOS/actions/runs/47494865356) and [PR CI](https://github.com/volcano-code/AetherOS/actions/runs/47494891956), each with all eight jobs passing, 566 contracts per Python version, Hermes 12/11/9/12 and Docker five scenarios/24 checks.
- [x] Implement an opt-in one-shot live acceptance adapter/workflow with an owner-reviewed manifest, exact prepared baseline retaining the historical affected file plus eight regressions, real Hermes/Docker and production GitHub delivery.
- [x] Preserve the historical [2026-12-05 partial attempt](https://github.com/volcano-code/AetherOS/actions/runs/47495055861): real baseline failure, real Hermes edit, eight passing Docker regressions, four successful Git object/ref POSTs and PR HTTP 403. Its [original report](docs/evidence/phase1-4-1-live-acceptance.json), partial branch, nine journal events, UNKNOWN and `diverged` observation are unchanged; no matching PR was observed in that attempt.
- [x] Validate live PR creation after owner confirmation of Actions PR permission using a new manifest/UUID, baseline, launch branch and independent approvals. [Run 47756967424](https://github.com/volcano-code/AetherOS/actions/runs/47756967424) reproduced the bug, passed the eight regressions and created draft PR #15 with five POST 201 responses and ten journal events. Preserve its [original report](docs/evidence/phase1-4-1-live-acceptance-2026-12-07.json) as overall `failed`, delivery `published`, effect `succeeded`, observation `unknown`.
- [x] Correct read-only observation of GitHub PR-list summaries by verifying the full detail response. [Run 47758799616](https://github.com/volcano-code/AetherOS/actions/runs/47758799616) rebuilt the original plan and matched PR #15 with 23 GETs, zero writes and no historical settlement update; retain its [separate report](docs/evidence/phase1-4-1-observation-2026-12-07.json). Product PR CI passed all eight jobs on attempt 2; both development PR #14 and product PR #15 remain draft and unmerged.
- [x] Add an authenticated owner approval application for existing host-prepared reviews (Phase 1.5). The original Phase 1.4.1 acceptance still used trusted-host receipts and called no model; later UI work does not change that evidence.
- [ ] Add user-facing task/Issue intake bound to an authenticated principal. The approval workbench cannot create tasks or select their owner, workspace or Harness.
- [ ] Admit model-generated proposals after the relevant Hermes dispatch gates. An authenticated approval page does not enable model-visible tools or authenticate every internal runtime entry point.
- [ ] Add durable operational retention and independently reviewed handling of partial live effects. UNKNOWN remains non-replayable; GitHub settings and launch-branch recreation are never automatic recovery.

See [Phase 1.4.1 implementation and evidence boundaries](docs/PHASE_1_4_1_ISSUE_LINKED_DELIVERY.md).

### Phase 1.5 — Authenticated approval workbench

The existing intent, exact-action permits, settlement, UNKNOWN handling and
GitHub connector remain the execution foundation from Phases 1.2–1.4.1. This
phase adds an authenticated owner decision boundary over those services.

- [x] Provision opaque 256-bit, short-lived owner credentials through a host-only API/CLI; store only their verifiers in private artifacts and keep tokens/verifiers out of the Ledger and application output.
- [x] Register a bounded durable review catalog for the three production services, with owner checks before private content reads, complete immutable review details and independent exact request/action/view bindings.
- [x] Expose immutable decision write plans from the existing services and atomically commit each original decision with its authenticated receipt under source, review, catalog and credential CAS guards.
- [x] Recheck credential/action expiry after acquiring the SQLite write lock; reject revocation races, stale bindings, conflicting decisions and pre-existing host decisions without adding execution authority.
- [x] Return the original receipt for an identical authenticated decision and restore it after restart; retain UNKNOWN and original execution histories without replay or retroactive authentication claims.
- [x] Deliver a Chinese ASGI approval UI with owner-scoped summaries, full edit/test/PR details, approve/deny and durable readback. Require exact origin and bounded same-origin JSON; render private text safely and keep credentials only in page memory.
- [x] Add private credential-file handoff/revocation, packaged static assets and a synthetic demonstration whose worker rejects execution. The HTTP surface has no task creation, capability administration, execution or credential-issuance route.
- [x] Pass 629 local contracts, including 59 new authentication/approval/HTTP contracts, and a real loopback HTTP smoke with 8 checks/22 requests and an independent server restart. The loopback smoke invokes no worker or provider.
- [x] Verify Chromium acceptance and authenticated-decision → Hermes/Docker integration coverage in [push CI](https://github.com/volcano-code/AetherOS/actions/runs/47782146025) and [PR CI](https://github.com/volcano-code/AetherOS/actions/runs/47782197694), each with nine successful jobs. The integration's GitHub peer remains simulated.
- [x] Persist exact-manifest capability admission and session pins, including revocation/restore guards, before extending the admitted proposal chain (Phase 1.6). Model-generated proposals remain gated by Hermes dispatch coverage.
- [ ] Add production identity deployment, account lifecycle, SSO/OIDC/MFA and authenticated user-facing task intake. Host-provisioned approval credentials do not implement these features.
- [ ] Complete encrypted artifact storage, reviewed retention and operational recovery. Add provider idempotency keys only where the selected connector supports and verifies them.

See [Phase 1.5 implementation, usage and evidence boundaries](docs/PHASE_1_5_AUTHENTICATED_APPROVALS.md).

### Phase 1.6 — Durable capability admission and session pins

- [x] Add an owner-scoped durable registry with append-only trust, pin and operation histories; store complete manifests in private artifacts and bounded metadata in the Ledger.
- [x] Bind actions to the exact trust grant and pin generations. Reject old actions after revoke/regrant of identical bytes or A → B → A migration; require a new reviewed action.
- [x] Require explicit migration approval bound to owner, session, original pin head and target trust grant. Reject stale, conflicting and repurposed requests.
- [x] Include capability heads in atomic workspace preparation, authenticated decision, claim, permit and consumption transactions; bind the narrow Hermes registry gateway to the same authority.
- [x] Restore durable workspace reviews without reviewing, pinning or migrating capabilities. Read current authority across independent connections rather than caching it in a process.
- [x] Preserve ownership-guarded settlement and UNKNOWN after a post-consumption revoke. Capability revocation does not replace the actual workspace write fence or prove an in-flight effect stopped.
- [x] Keep legacy in-memory admission and original action/review formats compatible. Reject silent promotion of an old unbound action into durable mode.
- [x] Add deterministic two-connection race contracts and a required fresh-process capability probe in the real pinned-Hermes CI job.
- [x] Verify implementation `e8ba613` in [push](https://github.com/volcano-code/AetherOS/actions/runs/48006968830) and [PR](https://github.com/volcano-code/AetherOS/actions/runs/48007043679) CI, both 9/9 on attempt 1 with 697 contracts per Python version, the new 17-check real-Hermes probe and all existing runtime gates. Preserve raw reports and verified artifact digests in the [Phase 1.6 evidence index](docs/evidence/phase1-6-ci-evidence-2026-12-08.json); subsequent documentation-head status is tracked on draft PR #17.
- [ ] Add authenticated capability administration and reviewed migration UI when the product requires it. The current API remains trusted-host-only.
- [ ] Extend durable policy lifecycle to other services only under their own reviewed contracts; current Docker/GitHub service policies are not CapabilityRegistry consumers.
- [ ] Admit a bounded model-generated proposal path with independent evaluation, exact review and explicit runtime-route exclusions. Full model-visible tool access remains gated.

See [Phase 1.6 implementation, usage and evidence boundaries](docs/PHASE_1_6_DURABLE_CAPABILITY_ADMISSION.md).

## Active and upcoming delivery milestones

### Phase 1.7a — Runtime admission and version assessment

- [ ] Compare the current Hermes pin with the exact v1.0.2 candidate on an isolated compatibility branch; record old/new source identities, API/import changes, relevant upstream checks and dependency/license changes.
- [ ] Admit a complete AIAgent proposal process with a private runtime home, minimal environment, reviewed configuration and provider endpoint, bounded inputs/outputs/time/usage, and verified exclusions for plugins, background calls and unadmitted routes.
- [ ] Keep model-visible tools disabled. An empty toolset and a child process do not prove startup or provider isolation.
- [ ] Run a clearly labeled real-provider smoke only in an authorized environment with configured credentials and a cost limit. Missing access is blocked evidence, never a mock success.
- [ ] Keep the current pin if it satisfies the proposal gates; promote a candidate only after compatibility and existing regression gates pass. Record the decision without opening a second runtime.

### Phase 1.7b — Bounded model-generated software proposals

The checked items have offline verification using fixture completions.

- [x] Give Hermes a host-selected, revision-bound Issue/context bundle and require a closed structured proposal schema for one allowlisted existing text file.
- [x] Treat all model output as untrusted data; validate file identity, before-content digest, replacement limits and schema before preparing a review.
- [x] Reuse the existing workspace, Docker and GitHub services, with independent exact decisions for each action. Model output cannot grant authority.
- [x] Admit at most two proposal attempts by default: an initial proposal and one repair from bounded development-test feedback. Each changed action requires a fresh review.
- [x] Keep oracle tests outside the model's writable context. Invalid output, exhausted budget, stale source and uncertain effects stop their respective paths without silent retries.
- [x] Complete a [local Qwen3 proposal, browser approval, isolated test and patch reconstruction](docs/evidence/r3-02/README.md). Measure token usage and keep a rejected case.
- [ ] Validate any separately authorized external model path and live draft publication in one trace.

### Phase 1.8 — Independent task evaluation

- [x] Version ten public development tasks and ten separately authored, sealed tasks. Test the broken, reference and equivalent variants on both suites.
- [x] Check the public profile and private commitment separately. Keep held-out material outside the repository, candidate contexts and CI.
- [x] Compare a shared first attempt and one permitted repair with scripted responses. Freeze all development candidates before independent grading.
- [x] Preserve every planned task and started attempt. Report independent outcomes, development misses, approval and execution counts, latency, failure reasons and missing usage. Recompute summaries without dispatch.
- [ ] Freeze an approved real inference route and its budget before measuring model performance. No held-out agent attempt has been made.

### Phase 1.9 — Task application and operational visibility

- [x] Export an owner-only patch after tested local delivery and record an immutable acceptance or return reason.
- [ ] Measure model-driven correction after an actual development failure. Add a bounded cross-file application case.

- [x] Accept authenticated tasks from a host-defined offline Issue catalogue. Bind the owner to the credential and the workspace and image policies to the local host.
- [x] Show the proposed diff, per-round development results, historical receipts and simulated delivery commit. Require separate edit, test and delivery decisions.
- [x] Run the worker separately. Support bounded polling, cancellation, blocked and UNKNOWN outcomes and restart without automatic replay.
- [x] Publish a [local demo, browser probe and runbook](docs/PHASE_1_9_OFFLINE_WORKBENCH.md).
- [ ] Extend the offline application to separately authorized external providers and real product delivery links. Verify actual usage, latency and billing.
- [x] Link tasks, proposals, sessions, authenticated decisions and effects for [owner-only terminal trace downloads](docs/PHASE_1_9_OFFLINE_WORKBENCH.md#核对一次任务的审批与执行). Keep raw identifiers and source text out of the JSON.
- [x] Run an [offline recovery regression set](scripts/aetheros_release_checks.py) and publish an [interview walkthrough](docs/INTERVIEW_WALKTHROUGH_ZH.md).

### Phase 1.10 — Governed MCP and measured repository retrieval

- [x] Exercise two read-only snapshot tools through the pinned Hermes MCP client. Verify server identity, transport, schema, result size, timeout, cancellation and exact dispatch.
- [x] Reject sampling, elicitation, manifest drift and write tools in this profile. Keep the model tool registry empty.
- [x] Establish revision-bound file/symbol/lexical retrieval with citations and compare it with the fixed-context baseline on independent tasks.
- [x] Freeze [paired development and held-out families](docs/evidence/r2-02/README.md) for retrieval v2, with budget checks and an offline host-only split validator.
- [x] Run [S/L/F/D/H on the public pairs](docs/evidence/r2-03/README.md) with local BGE-M3, stage-wise recall, CPU measurements and replay from recorded vectors.
- [x] Complete the [seven-way ablation and single held-out comparison](docs/evidence/r2-04/README.md). BM25 passed both gates. Keep the application default unchanged.
- [ ] Bind retrieved public citations to an immutable proposal revision and show their evidence in the approval workbench.
- [x] Test cross-owner isolation, instructions embedded in source as inert data and malformed MCP replies.
- [ ] Measure retrieval effects on actual model proposals with separately approved usage. A general repository connector remains out of scope.

## Longer-term capability backlog

The following phases retain the Personal Super Agent vision. Prioritize them
from evidence produced by Phases 1.7–1.10; no phase is completed by an upstream
Hermes feature announcement.

### Phase 2 — Personal Memory and Context
- Integrate Hermes memory/provider capabilities rather than reimplementing memory storage.
- Add AetherOS user profile and task-context policy.
- Add session-scoped learning entries with evidence references and privacy controls.
- Add memory conflict, retention, correction, and user-control tests.

### Phase 3 — Harness, Skills, and capability governance
- Version Harness specifications and record immutable digests.
- Reuse Hermes Skills and MCP; add AetherOS trust review and session version pins.
- Require exact-digest review for changed capability manifests.
- Keep manifest declarations separate from actual OS sandbox enforcement.

### Phase 4 — Dynamic Multi-Agent orchestration
- Build Supervisor and specialist-worker contracts on top of Hermes SubAgents.
- Add task delegation, budgets, cancellation, independent review, and event correlation.
- Add A2A only after internal task/agent contracts are stable.
- Ensure each worker's external effects use the same Effect Kernel.

### Phase 5 — Always-on Personal Agent
- Add event-triggered and scheduled tasks using Hermes scheduling where appropriate.
- Add durable pause/resume and process-restart recovery.
- Add Browser/Playwright integration and event notifications.
- Reconcile uncertain external operations before any new dispatch.

### Phase 6 — Controlled two-level RSI
- Session-level learning remains scoped and cannot publish global Harness changes.
- Aggregate cross-task evidence into versioned declarative Playbook candidates.
- Run isolated probes on fixed tasks and sealed OOD sets.
- Bind evaluations to candidate, baseline, benchmark, OOD, model route, and budget digests.
- Require minimum evidence, no safety regression, bounded OOD regression, and human approval.
- Keep source-code/model-weight/security-policy modification out of scope.

### Phase 7 — Security, Evaluation, and Observability
- Extend the evaluation and observability foundation delivered in Phases 1.7–1.9; basic task evidence is not deferred until this phase.
- Add threat-model-driven prompt injection, malicious Skill/MCP, capability, replay, and memory-poisoning tests.
- Add crash/fault injection around dispatch and settlement.
- Add ledger integrity checks and privacy-safe traces.
- Measure task success, recovery, duplicate-effect prevention, latency, token cost, and OOD generalization.

### Phase 8 — Product delivery
- Extend the minimal task product delivered in Phase 1.9; the full suite of centers is not a prerequisite for the first demonstrated workflow.
- Deliver Personal Dashboard, Agent Workspace, Task Center, Memory Center, Skills/Integrations, Harness Lab, and Security Center.
- Add deployment, migrations, backup/restore, CI/CD, docs, demos, and benchmark report.
- Publish only after reproducible end-to-end acceptance tests pass.

## Non-goals for the initial release

- A second Agent Runtime alongside Hermes.
- Autonomous modification of AetherOS' own runtime, execution/authorization rules or model weights. Reviewed changes to explicitly authorized target-repository files are the software-engineering product scope.
- Unbounded autonomous operation.
- Unreviewed permission expansion.
- Claiming exactly-once effects for arbitrary third-party APIs.
- Treating capability manifests as OS sandbox enforcement.
- Adding frameworks solely to increase the technology count.
