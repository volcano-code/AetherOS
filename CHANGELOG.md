# Changelog

## R3.0.0 replay kit · 2026-12-18

- [Download the offline kit and verify its checksum](releases/README.md). Recompute eight paired outcomes from public counts with the Python standard library.
- Compare the [application](docs/evidence/r3-10/application.md) and [agent](docs/evidence/r3-10/agent.md) walkthroughs. Each has a 90-second video, interview script and failure review.
- Record one new offline Qwen3 delivery check, with automated approval, a local Git fixture and an independent patch recheck. The Python library version remains 0.1.0.

## Unreleased

### R4.26.0-rc1 offline replay candidate

- Added execution feedback, alternative edit decisions, independent acceptance, annotated approvals and reversible delivery rehearsal for supported Python snapshots.
- Added two rule-only options, a shared workbench scorecard and a portable rehearsal of an approved and a blocked candidate.
- Published separate development, blind and native task records. Development reached 10/12. All three strategies scored 0/24 on fresh tasks, and 0/6 separate native tasks completed delivery. Coder and participant outcomes remain unmeasured.
- Added [local instructions](docs/evidence/r4-26/local.md), [interview materials](docs/evidence/r4-26/INTERVIEW.md) and deterministic checks for the [candidate](releases/README.md).

### Local Qwen3 workbench

- Add an opt-in, networkless CPU provider to the existing one-turn Hermes bridge. Preserve scripted replies as the default and pin each workbench to its original profile.
- Allow owners to download a tested patch and record acceptance or return. Rebuild the commit from a clean Git index and run both suites in Docker.
- [Inspect one accepted example and one denied edit](docs/evidence/r3-02/README.md).

### Paired retrieval decision

- Add a redundancy penalty and early stopping to the [seven-way public comparison](docs/evidence/r2-04/README.md).
- Freeze BM25 before the one-pass comparison with symbol search. Persist both rankings before an independent scoring process can consume the labels. Publish only the paired aggregate for the held-out split.
- Rebuild development rankings and check the resulting decision offline. Leave the workbench default unchanged.

### Local vector search and reciprocal rank fusion

- Compare symbol, BM25, two-way fusion, local BGE-M3 and three-way fusion in a networkless container. Verify all returned citations and score each stage of context selection.
- [Replay public results](docs/evidence/r2-03/README.md) with recorded vectors, without a model server or a Docker daemon.

### Paired retrieval data and validation

- Publish [12 development families](evals/retrieval/v2/development.json) and a single commitment for 12 separate held-out families. Each family has two queries against one snapshot.
- Check statement annotations, input fields, overlap and byte limits offline. Explore the [public examples](docs/evidence/r2-02/README.md) before running retrieval experiments.

### Phase 1.10 — Cross-file retrieval and a read-only MCP experiment

- Compare fixed context, paths, symbols and BM25 over ten [independent public snapshots](evals/retrieval/v1.json). Verify each cited revision, line range, text and digest under one byte budget.
- Bind each search and follow-up read to its host session, approved range and single-use dispatch. Exercise the pinned Hermes MCP client in a separate networkless container.
- Add [offline benchmark, paired latency and replay commands](docs/PHASE_1_10_RETRIEVAL_MCP.md). Keep the proposal worker and its model-visible tools unchanged.

### Phase 1.9 — Offline release checks and workflow traces

- Verify linkages between offline proposals, sessions, decisions and dispatches. Let owners download a small JSON trace for completed workflows.
- Report revoked edit capabilities as blocked before the claim. Keep uncertain outcomes visible after process loss.
- Add an offline regression command, cross-process recovery checks, browser download verification and a [Chinese interview guide](docs/INTERVIEW_WALKTHROUGH_ZH.md).

### Phase 1.8 — Versioned offline evaluation

- Expand the public development catalogue and browser intake from three to ten Python defects. Preserve the original three manifest digests.
- Freeze a separate ten-task private split. Publish only its commitment. Check failing baselines, reference implementations and equivalent solutions without model calls.
- Add [paired batch execution and report replay](docs/PHASE_1_8_BATCH_EVALUATION.md) with a durable plan, per-attempt approval and snapshot evidence, explicit failure denominators and independent grading after all repairs finish.

### Phase 1.9 — Offline Issue workbench

- Add authenticated, owner-scoped intake for three sample Issues, idempotent submission, a task timeline and cooperative cancellation. Keep the existing approval-only application available.
- Run approved work in a separate local process. Recover durable progress, preserve uncertain outcomes and prevent duplicate proposals or dispatch after a restart.
- Show the complete diff, per-round development results, verified receipts, budget use and local Git delivery evidence. Add a [one-command demo and browser acceptance guide](docs/PHASE_1_9_OFFLINE_WORKBENCH.md). Model responses and GitHub endpoints are simulated.

### Phase 1.7b — Offline repair and evaluation foundations

- Bind up to two independently approved proposal, edit and test rounds to a single Issue and immutable Git parent. Restore settled candidates from private storage and keep unconfirmed attempts occupied.
- Separate writable source from read-only tests. Require confirmed development failures for retry and bind one draft plan to the final verified round.
- Add three public Python tasks and an independent behavior grader. [Run both offline probes](docs/PHASE_1_7B_OFFLINE_REPAIR.md). Live inference and live product publication remain unverified for this workflow.

### Phase 1.6 — Durable capability admission and session pins

- Add an explicit owner-scoped `DurableCapabilityRegistry` with append-only trust, pin and operation histories. Persist complete manifests in private immutable artifacts and bounded references in the Ledger; validate schemas, identities and current grants on reads without an authority cache.
- Bind workspace and narrow Hermes registry actions to the exact trust grant and pin generations. Revoke/regrant of identical bytes and A → B → A migration cannot revive earlier actions. Require explicit session migration approval over the original pin and target grant; reject stale or repurposed operation requests.
- Include admission stream heads in atomic preparation, original/authenticated decision, claim, permit and consumption transactions. Restore the original durable workspace pin without granting again. Reject owner/store mismatch and durable authority stored inside the editable workspace.
- Separate admission guards from ownership guards: revoke-before-consume blocks a new dispatch, while post-consumption settlement and UNKNOWN still record the actual execution history. Capability revocation does not replace workspace write fencing or authorize automatic replay.
- Preserve legacy in-memory admission, v1 action digests and v1/v2 review artifacts; durable actions use an admission-bound v2 digest and v3 workspace artifact. A generic unbound gateway rejects those actions, and durable recovery cannot silently adopt an old unbound review.
- Add deterministic two-connection races and a required independent-process admission probe in the existing real-Hermes CI job, preserving the separate Chromium, Docker and provider evidence scopes. See [Phase 1.6](docs/PHASE_1_6_DURABLE_CAPABILITY_ADMISSION.md) and [ADR 0005](docs/adr/0005-durable-capability-admission.md).
- Pass all **697 local contracts**, including 68 new core/integration contracts, plus Ruff, Python compilation and whitespace checks. Actual cloud results are recorded separately from controlled local execution fixtures.
- Verify implementation `e8ba613` in [push CI](https://github.com/volcano-code/AetherOS/actions/runs/48006968830) and [PR CI](https://github.com/volcano-code/AetherOS/actions/runs/48007043679), both 9/9 jobs on attempt 1. Each Python version passed 697 contracts; the new real-Hermes admission probe passed 17 checks with one worker call and zero consumer authority mutations. Preserve the original JSON reports and four verified ZIP digests in the [evidence index](docs/evidence/phase1-6-ci-evidence-2026-12-08.json), including the separate Chromium13, Docker24, authenticated-delivery23 and HTTPS5/9GET/0write scopes.
- Keep capability administration trusted-host-only and scope this lifecycle to existing workspace/registry consumers. Docker/GitHub policies, full runtime admission, model-generated proposals and encrypted artifact retention remain separate work. Preserve all prior failed/UNKNOWN reports without rewriting them.

### Phase 1.5 — Authenticated approval workbench

- Add a Chinese owner-scoped approval UI and bounded ASGI API for existing workspace edits, isolated test runs and GitHub draft-PR reviews. Restore complete private review details through the production services; the browser cannot create tasks, select an owner/workspace, grant capabilities or invoke execution.
- Put decision-relevant targets, diffs, commands and PR text in the main panel while retaining all original fields and bindings in expandable technical verification. Describe the current approval operation's lack of dispatch without inferring a task execution state from an older decision. Extend real browser assertions to verify both the primary content and complete expandable details.
- Add host-provisioned 256-bit bearer credentials with a one-hour default/24-hour maximum lifetime, durable revocation and private immutable verifier storage. Keep raw tokens and verifiers out of the Ledger and application output; the host CLI hands the token to a new 0600 file under a private directory instead of stdout or argv.
- Add a durable catalog limited to 1000 reviews, exact owner/request/action/review-digest bindings and owner checks before private artifact loading. Lists return bounded metadata and generic operation labels; opening a detail separately verifies its complete review and current availability.
- Extract immutable `DecisionWritePlan` values from the three original services without changing their host decision behavior. Atomically commit the original decision and authenticated receipt with source-event references, catalog/review guards and the current credential stream head. Reject conflicting/stale decisions and refuse to attach new authenticated provenance to an older host-created decision.
- Recheck authority expiry after acquiring the SQLite write lock. A credential revocation committed first or an expired credential/action prevents both decision and audit writes; a later revocation preserves the historical receipt. Identical authenticated submissions return the original receipt without another event, permit or execution.
- Require configured HTTPS/exact origin, or explicitly enabled loopback HTTP, bounded same-origin JSON, closed request fields and sanitized errors. Render private content as DOM text, apply restrictive response headers and keep browser credentials in page memory; clearing the session does not persist credentials or private review content.
- Package the static assets and optional web server, add a synthetic demonstration with execution disabled, and add Chromium plus authenticated-decision → Hermes/Docker probes to Cloud CI. The latter still uses an explicit simulated GitHub peer; it is distinct from Phase 1.4.1's real provider publication.
- Verify implementation [`6141deb`](https://github.com/volcano-code/AetherOS/commit/6141deb7a923465dd340b1a0dda632876978c543) locally with **629 passing contracts**, including 59 new contracts, Ruff, Python compilation and JavaScript syntax checks. The real loopback HTTP smoke passed 8 checks/22 requests, including an independent server restart. Both [push CI](https://github.com/volcano-code/AetherOS/actions/runs/47782146025) and [PR CI](https://github.com/volcano-code/AetherOS/actions/runs/47782197694) completed with nine successful jobs.
- Verify UI follow-up `445fd2d` in [push CI](https://github.com/volcano-code/AetherOS/actions/runs/47784203751) and [PR CI](https://github.com/volcano-code/AetherOS/actions/runs/47784215164), both 9/9 jobs with 629 contracts per interpreter. Preserve the separately verified 13-check browser report and actual screenshot, plus the initial 23-check authenticated Hermes/Docker delivery and 24-check isolation reports, with [file digests and original run identities](docs/evidence/phase1-5-ci-evidence-2026-12-07.json).
- Document the scoped authentication boundary and remaining work in [Phase 1.5](docs/PHASE_1_5_AUTHENTICATED_APPROVALS.md). Internal Python hosts remain trusted, capability admission remains in memory, and model-generated proposals/full-runtime admission, task intake, SSO/MFA, encryption and lifecycle retention remain pending. Preserve all original Phase 1.4.1 failed/UNKNOWN reports and the existing product PR unchanged.

### Phase 1.4.1 — Issue-linked delivery

- Add a strict read-only GitHub Issue client, private immutable source snapshots and atomic task/Issue association with explicit trusted-host owner, goal and Harness.
- Bind Issue identities and source/artifact/Ledger digests into version 2 delivery approval and result evidence; preserve version 1 unbound review compatibility and offline historical reads.
- Revalidate the original open Issue before claim and each remote mutation. Reject stale sources without automatic refresh or replay; retain UNKNOWN after uncertain partial effects.
- Add a PR provenance block with Issue URL and source/test digests, keeping raw Issue text outside the PR and Ledger.
- Extend the standard Hermes/Docker plus simulated-provider delivery probe to 20 checks, and actual read-only HTTPS to five checks/nine GET requests including Issue #13.
- Verify implementation `5439f2c` in [push CI](https://github.com/volcano-code/AetherOS/actions/runs/47494865356) and [PR CI](https://github.com/volcano-code/AetherOS/actions/runs/47494891956), each with eight successful jobs and 566 contracts per Python version. Real Hermes checks passed 12/11/9/12 and Docker passed five scenarios/24 checks.
- Preserve the historical 2026-12-05 owner-manifest-controlled [live acceptance](https://github.com/volcano-code/AetherOS/actions/runs/47495055861): actual Docker reproduced the Harness bug, the real Hermes worker completed the reviewed edit, and all eight regressions passed in actual Docker. Both containers were confirmed terminated and removed.
- Preserve that attempt's partial outcome: four Git object/ref POSTs returned 201 and PR creation returned 403; nine journal events end at `pull_request/before`. The effect and workflow remain UNKNOWN after a read-only `diverged` observation, with no matching PR observed. The [original report](docs/evidence/phase1-4-1-live-acceptance.json) and partial branch are retained without retry or cleanup; the particular permission-policy cause remains an inference.
- After owner confirmation of Actions PR permission, execute a fresh [2026-12-07 live attempt](https://github.com/volcano-code/AetherOS/actions/runs/47756967424) with a new reviewed manifest/UUID, baseline, launch branch and independent approvals. Real Docker reproduced the defect, the real Hermes edit completed, the same eight regressions passed and both containers were removed. Five POSTs returned 201, ten journal events completed and [draft PR #15](https://github.com/volcano-code/AetherOS/pull/15) settled as delivery `published` and effect `succeeded`.
- Keep that [original report](docs/evidence/phase1-4-1-live-acceptance-2026-12-07.json) unchanged as overall `failed` with subsequent observation `unknown`. After correcting the PR-list/detail compatibility bug, a [separate read-only run](https://github.com/volcano-code/AetherOS/actions/runs/47758799616) reconstructed the exact original plan and matched PR #15 using 23 GETs and zero writes, without updating historical settlement or accessing the private Ledger. Preserve its [separate report](docs/evidence/phase1-4-1-observation-2026-12-07.json).
- Verify product PR #15 in [Cloud CI 47757130710](https://github.com/volcano-code/AetherOS/actions/runs/47757130710), attempt 2, with all eight jobs successful. Development PR #14 and product PR #15 remain open drafts and unmerged. These host-prepared runs call no model and do not supply an authenticated approval UI.

### Fixed

- Reject non-string Harness policy keys recursively instead of coercing them with `str()`, which could silently discard distinct approved entries through collisions. Valid string-key policies retain their canonical digest and deep immutability. Eight regression tests cover invalid and colliding keys, nested collections, digest stability and mutation isolation.
- Preserve the affected `7079d3f` source in the historical baseline `f19689b9eab43b25a08a5d26752c3e070ac84cb8` and the new independently reviewed baseline `2c1cd55d17269f8a22b340e037ef7b5da0520d55`, with the same eight regression tests. Each product replacement is restricted to `aetheros/harness/schema.py`; test evidence and provider publication evidence remain separate.
- Fix read-only PR observation that applied full-detail validation to GitHub list summaries missing `maintainer_can_modify`. Resolve only a valid fixed-repository candidate, fetch its detail and retain every approved-property check. Make the provider fixture return realistic partial list summaries and add four contracts for successful observation, invalid candidate identity, detail drift and candidate substitution. The observer fix `91b240b` passed 570 local contracts, Ruff and compilation; [push CI](https://github.com/volcano-code/AetherOS/actions/runs/47758739431) and [PR CI](https://github.com/volcano-code/AetherOS/actions/runs/47758746178) each passed all eight jobs with 570 contracts per Python version.

### Added
- Initial AetherOS Phase 0 repository scaffold.
- Phase 1 isolated subprocess adapter for the pinned Hermes `run_agent.AIAgent` public facade.
- Ledger-backed TaskOrchestrator correlating task, execution, Hermes session, and Harness digests.
- Explicit live Hermes smoke script; model-visible toolsets remain disabled until Effect Kernel dispatch integration.
- Task state transition contract.
- Immutable, content-addressed Harness specification.
- Action-digest-bound human approval contract.
- Conservative controlled-RSI promotion gate.
- Hermes runtime adapter protocol and pinned submodule provenance.
- Agnes-inspired ADR for Event Ledger, Effect Sandwich, capability governance, and two-level RSI.
- SQLite hash-chained Event Ledger with deterministic replay and task projection.
- Effect Coordinator with durable intent, one-shot permit, settlement, UNKNOWN, and reconciliation states.
- Exact-digest capability trust and session version pin contracts.
- Session-scoped learning and evaluation-bound cross-task Playbook promotion.
- Deterministic fault-path tests for tampering, stale writers, permit reuse, crash recovery, and RSI promotion gates.
