# ADR 0004 — Authenticate approval without expanding execution authority

Status: Accepted for Phase 1.5.

## Context

Workspace edits, Docker tests and GitHub delivery already persist exact owner
decisions, but their ApprovalRequest values are trusted internal host inputs.
The project needs an operable approval interface and evidence of who submitted
a decision through that interface. Approval must remain separate from execution.

## Decision

Use host-provisioned, short-lived opaque credentials and a bounded durable
catalog of original reviews. Display complete private review content after owner
checks. Expose a small ASGI API and packaged Chinese web UI; serve it through
optional Uvicorn. The base domain package keeps its standard-library dependency
boundary. Only the host can provision credentials or register a review.

Extract immutable decision write plans from the three existing services. Commit
their original decision and the authentication receipt in one Ledger batch,
with source, catalog, review and credential CAS guards and an admission deadline
checked after acquiring the database write lock. No HTTP operation creates an
execution permit or invokes a worker/provider.

Credentials contain a random 256-bit secret. Persist only its verifier in a
private immutable artifact; record validity and revocation in the Ledger.
Use exact same-origin request checks, bounded strict JSON, no cookies/query
authentication, text-only private rendering and no browser persistent token store.

## Consequences

The UI can reliably attribute its own exact decisions, including after restart,
and existing services can consume those decisions without another execution
path. Revocation and conflicting decisions have a single transactional order.
An interrupted HTTP response requires receipt readback; it does not trigger a
blind retry or undo a committed decision.

The trusted host, clock, filesystem and current capability policy remain trust
boundaries. This decision does not add account registration, federated identity,
distributed session management or model-visible tool admission. Public deployment
and credential/artifact retention need separate operational review.

## Validation

See [Phase 1.5 implementation and evidence](../PHASE_1_5_AUTHENTICATED_APPROVALS.md).
