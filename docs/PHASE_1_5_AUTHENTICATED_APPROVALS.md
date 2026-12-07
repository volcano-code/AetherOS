# Phase 1.5 — Authenticated approval workbench

## Delivered scope

The approval workbench gives an authenticated owner a concrete view of an
already prepared edit, test run or GitHub delivery. It records an exact approve
or deny decision through the existing production services. Execution remains a
separate host operation with its original capability, permit and freshness gates.

The web application has a Chinese interface with an owner-scoped review list,
full review details, approve/deny controls and durable decision readback. The
host registers reviews and provisions short-lived credentials; the browser
cannot create tasks, choose a workspace, grant a capability or invoke execution.
Hermes remains the sole Agent Runtime, and model-visible tools remain gated.

The previous [Phase 1.4.1](PHASE_1_4_1_ISSUE_LINKED_DELIVERY.md) live publication
and its independent observation retain their original records. This phase does
not replay that writer, update product PR #15 or rewrite an UNKNOWN outcome.

## User flow

1. The trusted host prepares a review using WorkspaceTaskService,
   TestExecutionService or GitHubDeliveryService, then registers it in the Inbox.
2. The owner enters a host-provisioned credential. The server resolves the owner
   from the admitted credential; a browser-supplied user ID has no authority.
3. The list returns bounded metadata. Opening one item loads its complete
   private review and verifies its relationship to the original pending action.
4. Approve/deny submits only the request ID, action digest, review artifact
   digest and chosen decision. The owner identity comes from authentication.
5. The original service decision and authenticated receipt commit together.
   The page says the decision was recorded and execution has not been started.
6. A separate trusted host may subsequently consume the same original decision.
   Reloading the page or restarting the service does not create another permit.

```mermaid
sequenceDiagram
    participant U as Owner browser
    participant A as Approval API
    participant R as Review services
    participant L as Event Ledger
    U->>A: Bearer credential and selected review
    A->>L: Verify credential and owner catalog
    A->>R: Restore exact pending review
    R-->>U: Complete review through API
    U->>A: Decision and three exact bindings
    A->>R: Plan original decision writes
    A->>L: Atomic decision and authentication receipt
    L-->>U: Durable receipt through API
```

## Identity and credential lifecycle

`ApprovalCredentials` issues an opaque token containing a public UUID and a
random 256-bit secret. Default lifetime is one hour, with a maximum of 24 hours.
The token is returned to the provisioning host once. Its SHA-256 verifier lives
in an immutable private `DeliveryArtifactStore`; the Ledger contains only
identity, validity times and the artifact digest. Neither raw tokens nor their
verifiers enter the Ledger, JSON reports or application logs.

Authentication checks the private artifact, hash-chain history, exact owner,
validity window and revocation status. Malformed, unknown, expired, revoked or
unreadable credentials produce the same public 401 response. The server does
not discover GitHub/model credentials or accept a token from a query or cookie.

Revocation appends an event to the credential stream. An approval transaction
guards that exact stream head, so a revocation committed first prevents the
decision. A decision that commits first remains a historical owner decision;
later credential revocation removes access and does not retract that decision.
Historical receipt verification checks the original credential admission and
validity window, while allowing a later legitimate revocation.

The host clock and private host account are trusted. This is a provisioned
approval credential mechanism; account registration, enterprise identity
federation and multi-factor authentication are separate product work.

## Review content and isolation

| Review | Complete owner-visible content |
| --- | --- |
| Workspace edit | Task goal, action scope, allowed path, original/replacement digests, full unified diff and replacement text. |
| Isolated tests | Fixed command/profile, exact file snapshot and revision, backend/image identity and resource policy. |
| GitHub delivery | Repository identity, base/head/tree/commit, exact draft PR title/body, full file diff, Issue provenance and passed-test evidence. |

All views come from production review restoration and private artifacts. An
immutable host-admitted catalog binds the owner, adapter, source reference,
request/action identity and content digest. It has a maximum of 1000 reviews;
there is no browser API for registering an arbitrary ID or filesystem path.
The configured adapters, credentials and Inbox share one SQLiteEventStore.

Owner checks happen before loading private review artifacts. Requests for an
unknown review and another owner's review both return 404. The index is read
once per list; list entries use generic operation labels and contain no private
detail. A list's `availability_checked=false` means that opening the detail is
required to establish current approvability. Expired, changed, already claimed
or otherwise unavailable reviews cannot be approved.

Private credentials and Inbox artifacts must be outside every admitted editable
workspace. Their existing storage implementation enforces owner-only directories
and files, no-follow paths, bounded immutable JSON and integrity checks. The
files are plaintext; deployment encryption and lifecycle retention remain pending.

## Atomic decisions and failure semantics

The three existing services expose `plan_decision()` returning an immutable
`DecisionWritePlan`. It computes the same original decision event and CAS
dependencies used by `record_decision()`, without writing or executing anything.
The existing host API delegates to that method and retains its prior behavior.

The Inbox adds its authenticated receipt and guards for the catalog, review and
credential. One `append_batch()` commits the original decision and receipt, or
neither. The receipt binds the source event ID and payload digest. Preparing or
persisting an approval never creates a worker lease, consumes an execution
permit, runs Docker or performs a GitHub mutation.

The batch also receives the earlier of credential and action expiry. It checks
that deadline after `BEGIN IMMEDIATE` has acquired the database write lock and
the stream guards have passed. Waiting for the lock cannot admit an already
expired decision. The clock hook is trusted host code and performs no I/O.

| Situation | Result |
| --- | --- |
| Same exact authenticated decision submitted again | Return its original receipt without another event or permit. |
| Opposite decision or changed request/action/view digest | Reject with a conflict. |
| Concurrent approve and deny | At most one source decision and one matching receipt commit. |
| Audit insert fails after a source insert within the batch | Roll back both writes. |
| Credential revoked or authority expires before admission | Reject without recording either decision. |
| Original service already has a host-created decision | Do not attach new authenticated provenance to that older decision. |
| Request disconnects after recording starts | The write may still commit; read the original receipt to determine the result. No automatic write retry is performed. |
| Review has been claimed, executed or become UNKNOWN | No new approval authority, adoption or execution replay. Historical authenticated decisions remain readable. |

Recording a denial does not call the service's execution/cancellation path.
The UI therefore describes a recorded refusal, rather than claiming that a task
has reached a terminal cancellation state. Current approval decisions are final
for their exact request; replacement actions require a new host-reviewed request.

## HTTP and browser boundary

`ApprovalWebApp` is a small standard-library ASGI application. Uvicorn is an
optional `web` dependency, pinned to 0.55.0. The app has four API routes:

| Method | Route | Operation |
| --- | --- | --- |
| GET | `/api/me` | Read authenticated owner and credential expiry. |
| GET | `/api/reviews` | Read that owner's review summaries. |
| GET | `/api/reviews/{UUID}` | Read one complete review and durable receipt. |
| POST | `/api/reviews/{UUID}/decision` | Record one exact approve/deny decision. |

HTTPS is required by default. Explicit loopback HTTP is available for local
development and isolated CI. The configured scheme, Host and Origin are exact;
the application does not interpret proxy or forwarded headers as authority.
POST requires same-origin JSON, exactly four fields and at most 4096 bytes.
Duplicate JSON keys/headers, ambiguous framing, encoded paths, invalid Unicode,
compressed bodies and query parameters are rejected. Body reception has a
bounded timeout/chunk count. Blocking store operations run in worker threads so
one SQLite wait does not block the ASGI event loop.

The server returns `no-store`, a restrictive CSP, `nosniff`, no-referrer and
frame restrictions. Private text uses DOM text nodes, including complete diffs
and PR bodies. No external resources or browser persistent credential storage
are used. The credential stays in page memory; login clears the input, and
logout/page exit clears private content and aborts pending requests. A reload
requires entering the credential again.

Deploy with access logs disabled and explicit proxy settings, as the example
does. An outer server that logs rejected query strings could otherwise retain
an accidentally pasted token before the application rejects it. Public hosting,
edge rate limits and production identity deployment remain operator work.

## Running the private demonstration

The demonstration uses synthetic files and real approval/domain persistence.
Its worker client rejects any invocation, so approval cannot edit even the demo
files. It creates Alice's two reviews and Bob's separate review to make owner
isolation visible. Use a new directory for initialization:

```bash
python -m pip install '.[web]'
python scripts/aetheros_approval_demo.py init --data-dir /tmp/aetheros-approval-demo
python scripts/aetheros_approval_demo.py serve --data-dir /tmp/aetheros-approval-demo --port 8765
```

Open `http://127.0.0.1:8765`. Read the credential locally from the private
`alice.token` or `bob.token` file identified by initialization and enter it in
the password field. Do not paste credentials into URLs, shared logs or issues.
Stop and run `serve` again with the same directory to inspect the same decisions.
Initialization refuses an existing or partial database instead of silently
replacing its reviews. The example does not load the user's real project.

The installed host CLI can issue a new credential or revoke one:

```bash
python -m aetheros.approvals issue \
  --data-dir /tmp/aetheros-approval-demo \
  --owner demo:alice --ttl-seconds 3600 \
  --token-file /tmp/aetheros-approval-demo/alice-new.token

python -m aetheros.approvals revoke \
  --data-dir /tmp/aetheros-approval-demo \
  --credential-id CREDENTIAL_UUID
```

The token file must be new and its parent owner-only. The CLI never prints the
secret or accepts it on argv. A failed file handoff revokes the newly issued
credential. Issuing/revoking credentials is a trusted-host administrative action,
not a web route. Real hosts should assemble their independently admitted services
and register original pending reviews through the library API.

## Verification

The implementation passed **629 local contracts**, including 59 new contracts
covering credentials, CLI handoff, all three production adapters, atomic decision
recording, expiry/revocation races, owner isolation and ASGI behavior. Ruff,
Python compilation and JavaScript syntax checks passed. A real loopback HTTP
smoke exercised 8 checks and 22 requests, including an independent uvicorn
process restart, without invoking any worker or external provider.

Cloud evidence will be recorded from the actual run. The new ninth CI job runs
Playwright/Chromium against the real HTTP application and uploads only a bounded
JSON report and synthetic screenshots. A separate Hermes/Docker probe connects
authenticated decisions to the existing execution chain; its GitHub peer remains
an explicit simulator. Browser acceptance, real runtime execution and the earlier
real GitHub publication are distinct evidence scopes.

The clean wheel job reads the three packaged static assets from outside the
checkout. Dependency/license/SBOM checks install the optional web server as well
as the base package. The dependency manifest records optional runtime dependencies.

## Remaining work

The HTTP approval boundary is authenticated. Trusted Python hosts can still
construct internal `ApprovalRequest` values, so this does not authenticate all
possible runtime entry points. Capability admission remains host-provisioned and
in memory. Model-generated proposals, full Hermes dispatch admission, user-facing
task intake, historical execution/UNKNOWN dashboards, encrypted retention and a
general autonomous coding benchmark require their own implementation and evidence.

## References

- [Credentials](../aetheros/approvals/credentials.py), [Inbox](../aetheros/approvals/service.py), [adapters](../aetheros/approvals/adapters.py), [HTTP/UI](../aetheros/approvals/web.py).
- [Decision plans](../aetheros/security/decision.py), [atomic Ledger admission](../aetheros/ledger/store.py).
- [HTTP/browser probe](../scripts/aetheros_approval_probe.py), [synthetic host](../scripts/aetheros_approval_demo.py).
- [ASGI HTTP specification](https://asgi.readthedocs.io/en/stable/specs/www.html).
- [OWASP REST Security guidance](https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html).
