# Phase 1.6 — Durable capability admission and session pins

## Outcome and scope

A trusted host can persist an owner's exact capability review, session pin,
revocation and explicit pin migration in the Event Ledger. A new host process
reads that authority instead of granting it again. Workspace reviews and narrow
Hermes registry actions bind the particular admission generation, so approving
the same manifest later cannot revive an older action.

This phase extends the existing `CapabilityRegistry` consumers:

| Consumer | Durable admission behavior |
| --- | --- |
| `WorkspaceTaskService` | Guard preparation, owner decision, execution claim, permit issuance and consumption with exact capability stream heads. |
| `WorkspaceReviewRecovery` | Restore the original durable pin and action binding without reviewing, pinning or migrating authority. |
| `WorkspaceApprovalAdapter` / `ApprovalInbox` | Include the admission binding in the complete review and capability heads in the atomic decision transaction. Historical authenticated receipts remain readable after later revocation. |
| `HermesRegistryGateway` | Bind its exact reviewed registry tool to an owner/session admission generation and use that guarded gateway for permits and dispatch. |

The isolated-test and GitHub-delivery services have their own fixed backend or
connector policies and exact action approvals. They do not currently consume
`CapabilityRegistry`, so this change does not persist or revoke those policies.
The Phase 1.5 browser demonstration retains its explicitly synthetic in-memory
capability setup. Capability administration is a trusted-host Python API, not a
new browser administration route or an authenticated end-user grant service.

## Why the admission generation matters

A manifest digest identifies requested permission content. It does not identify
which authorization decision currently permits that content. Consider an action
prepared under manifest A: the owner revokes A, then approves the same bytes
again. Comparing only the manifest digest would incorrectly make the old action
usable. The same problem occurs when a session migrates A → B → A.

`CapabilitySnapshot` therefore contains an immutable pin, owner, admission
binding digest and exact Ledger stream-head guards. The durable binding includes
the current trust grant and pin generations. Every new review request establishes
a new trust generation; existing pins are not silently moved to it. Migration
also changes the pin generation, including migration back to an earlier version.

Old actions retain their original binding. A new grant, new session or explicit
migration requires a newly prepared action and its own exact action approval.
A changed version label or permission set is a changed manifest, not an update
to a previously approved review.

## Persistence and privacy

`DurableCapabilityRegistry` shares the host service's `SQLiteEventStore` and
uses private immutable `DeliveryArtifactStore` files for complete manifests.
The Ledger records bounded identity, digest, decision and artifact references.
Requested filesystem paths, commands, secret names and host lists stay in the
private manifest artifact rather than being copied into public reports or
Ledger payloads.

Trust, pin and operation histories are append-only and hash-chain verified.
Writes compare their source stream heads in the same SQLite transaction. Reads
revalidate the stored schema, owner, identities, artifact content and authority
relationships; there is no process-local authority cache. Independent hosts use
independent SQLite connections to the same database and observe committed
revocation on their next admission check.

The private store retains its existing bounded, immutable, no-follow,
owner-only filesystem checks. Files remain plaintext. The trusted host must
keep the Ledger and authority artifacts outside editable workspaces; workspace
construction rejects a durable authority root or database inside its edit root.
Encryption, backup policy, retention and garbage collection remain
separate work. A failed Ledger transaction can leave an unreferenced artifact;
that artifact alone cannot admit a capability.

The implementation accepts at most 128 entries in each permission collection
and a 64 KiB canonical manifest. Each capability stream is limited to 256
events, and one reconstruction is limited to 4096 events across its read set.
Reaching a bound fails closed; it does not truncate history, rotate a pin or
delete earlier grants. Planned retention and migration procedures must preserve
those authority relationships.

## Trusted-host usage

The host supplies the owner and manifest from its admitted configuration. These
internal approval objects are trusted inputs; constructing one in Python does
not authenticate an end user. For an existing workspace, review its exact
`WorkspaceSpec.manifest` rather than inventing a different permission descriptor.

```python
from uuid import uuid4

from aetheros.capabilities import CapabilityManifest, DurableCapabilityRegistry
from aetheros.delivery.artifacts import DeliveryArtifactStore
from aetheros.ledger.store import SQLiteEventStore
from aetheros.security.approval import ApprovalRequest, decide

store = SQLiteEventStore("/private/aetheros/ledger.sqlite")
registry = DurableCapabilityRegistry(
    store,
    DeliveryArtifactStore("/private/aetheros/capability-artifacts"),
    owner_id="alice",
)
manifest = CapabilityManifest(
    plugin_id="example.reviewed-tool", version="1",
    filesystem_read=("/workspace/example.txt",),
)

# Perform only when the host has actually obtained this exact owner decision.
request = ApprovalRequest(str(uuid4()), "alice", "sha256:" + manifest.digest)
approval = decide(request, actor_id="alice", action_digest=request.action_digest,
                  approve=True)
registry.review(manifest, approval=approval)
registry.pin("session-1", manifest)
snapshot = registry.admission_snapshot("session-1", manifest.plugin_id,
                                       owner_id="alice")
```

On restart, open the same Ledger and private artifact root, construct the
owner-scoped registry and read the snapshot. Do not run the review/pin portion
as application startup initialization. A missing, revoked or changed admission
is an error requiring a deliberate host decision.

```python
# Revoke before a pending action consumes its permit.
registry.revoke(manifest, request_id=str(uuid4()))

# To admit a new version or regrant the same version, obtain a fresh exact
# manifest review first. Existing session pins are intentionally not updated.
request = ApprovalRequest(str(uuid4()), "alice", "sha256:" + manifest.digest)
regrant = decide(request, actor_id="alice", action_digest=request.action_digest,
                 approve=True)
registry.review(manifest, approval=regrant)

# After that review, bind migration to the current old pin and target grant.
migration_digest = registry.migration_digest("session-1", manifest)
request = ApprovalRequest(str(uuid4()), "alice", migration_digest)
migration = decide(request, actor_id="alice", action_digest=migration_digest,
                   approve=True)
registry.migrate_pin("session-1", manifest, approval=migration)
```

The second example explicitly records a fresh target review; revocation alone
never makes a target admissible. A migration
decision binds the owner, session, prior pin head and target trust grant. A
generic manifest review cannot authorize migration, and a stale or cross-session
migration decision is rejected. Operation request IDs are owner-scoped and
cannot be repurposed for a different authority change. Exact duplicate handling
does not reinstate an operation superseded by later history.

For a workspace host, pass this registry to `WorkspaceTaskService` using the
same `SQLiteEventStore` object as its task service. For a narrow Hermes registry
binding, pass it to `HermesRegistryGateway` and issue permits through
`binding.issue_permit(action, approval)`. The binding constructs a new guarded
gateway; it does not mutate an unrelated generic gateway. An unbound gateway
rejects an action carrying a durable admission digest.

## Transaction and revocation semantics

Each admitted transition obtains a fresh capability snapshot and includes its
heads in the original operation's compare-and-swap transaction. A revocation
committed before the atomic permit-consumption transaction prevents that new
dispatch. Interleaving a revoke after an initial Python check cannot bypass the
transactional guard.

| Transition | Admission treatment |
| --- | --- |
| Prepare review / intent | Require the current owner/session manifest and commit under capability heads. A raced revoke leaves no visible prepared authority. |
| Register or decide an approval | Commit under capability, original source, review/catalog and credential guards as applicable. Approval still invokes no worker. |
| Claim / issue permit / consume permit | Revalidate the original admission generation and include exact heads in the original atomic transition. |
| Immediately before handler entry | Recheck admission after any SQLite lock wait. A consumed permit remains non-replayable even if this check prevents entry. |
| Settle success/failure or record UNKNOWN | Retain worker-ownership guards without requiring capability admission to remain active. Revocation cannot erase an already observed result. |
| Restart a pending workspace review | Verify the original manifest, workspace, review and pin generation without creating authority. |

Once permit consumption commits, work is in flight. Capability revocation does
not prove that an already invoked handler stopped, and does not guarantee that
every subsequent filesystem rename is prevented. The separate workspace fencing
protocol remains the actual cooperative write-exclusion boundary. A lost response
after consumption retains UNKNOWN semantics and is never automatically replayed.

This distinction is intentional: continuing to require a live capability when
writing settlement could prevent the system from recording a real completed
effect after a concurrent revoke. Admission governs new execution; ownership and
evidence govern how an admitted execution is recorded.

## Compatibility

- `CapabilityRegistry` remains the explicit legacy in-memory implementation.
  Its snapshots make no durable owner or stream-head assertion.
- Legacy `PreparedDispatch` values without `admission_digest` keep the original
  v1 action digest. Durable values use v2 and bind the exact admission digest.
- Workspace review artifacts use v3 for durable actions. Existing v1/v2
  artifacts remain readable without rewriting or attaching new authority.
- Durable recovery rejects an unbound legacy action. Moving a legacy task to
  durable admission requires a new reviewed action, not a silent upgrade.
- Earlier probes and failed/UNKNOWN provider reports remain historical evidence.
  No manifest upgrade or later CI result rewrites them.

## Verification

The complete local suite passed **697 contracts**, including the original 629
and **68 new contracts** (31 core and 37 integration). Ruff, Python compilation
and whitespace checks also passed. New deterministic contracts cover owner separation, private artifact/schema integrity, restart,
stale operations, grant/pin generation changes and two-connection revocation
races at real transaction boundaries. Integration contracts also cover historic
authenticated receipt reading, claim/permit/consume rejection and post-consume
settlement or UNKNOWN without replay.

The required cloud probe is:

```bash
python scripts/aetheros_capability_admission_probe.py \
  --output artifacts/compatibility/capability-admission.json
```

It runs in the existing pinned-Hermes Python 3.14 job and requires the actual
reviewed runtime. Distinct producer, consumer and revoker processes exercise
durable authority and original authenticated workspace decisions. The consumer
must restore without adding a review or pin. Revoked or changed authority, and
a fresh session with no pin, must produce no worker invocation or file edit. The public JSON
contains bounded identities, digests, counts and checks; raw credentials and
private permission/source text are excluded. Its in-process authenticated
decision uses the existing credential/Inbox services, not a new HTTP grant API.

### Verified cloud implementation

Implementation [`e8ba613`](https://github.com/volcano-code/AetherOS/commit/e8ba61301eb7c015c77a0ab58acf0657bcf74b07)
passed [push run 48006968830](https://github.com/volcano-code/AetherOS/actions/runs/48006968830)
and [PR run 48007043679](https://github.com/volcano-code/AetherOS/actions/runs/48007043679),
both on attempt 1 with **9/9 jobs successful**. Python 3.12 and 3.13 each passed
all **697 contracts**. [Development PR #17](https://github.com/volcano-code/AetherOS/pull/17)
is a draft stacked on PR #16; it remains separate from the historical product PR.

The downloaded PR-run reports establish the following results:

| Gate | Actual result and scope |
| --- | --- |
| New durable admission probe | **17/17 checks**, exact Hermes `f7e2898…`, Python 3.14.10, five independent-process scenarios and exactly one real worker invocation. Consumer admission mutations: **0**. |
| Original registry / workspace / recovery / fencing probes | **12 / 11 / 9 / 12** checks. Their original host-provisioned admission fixtures remain explicitly separate from the new durable probe. |
| Authenticated browser | **13 checks**, real Chromium, 20 HTTP requests and one server-process restart; zero execution attempts. |
| Real Docker containment | **24 checks** across five scenarios; container termination and cleanup confirmed. |
| Authenticated edit → tests → delivery | **23 checks**, actual Hermes and Docker, original credential/Inbox decisions, explicitly simulated GitHub peer and zero real provider writes. |
| Real GitHub HTTPS | **5 checks**, **9 GET requests**, **0 writes**; the PR probe reads its event base `1f03939…`. |
| Quality / package / compliance | Ruff, clean-wheel install including the new exports, dependency audit, license inventory and SBOM jobs all successful. |

The [complete new admission report](evidence/phase1-6-capability-admission-2026-12-08.json)
is preserved unchanged with file SHA-256
`29668fcdbcaa5b55c70cf783fc4cd53d19d05fc267dfb9c4c294b04394d549a2`.
It records distinct producer/consumer process identities, the original action
and authenticated receipt, unchanged authority history, one successful dispatch
and zero worker invocations for every rejected scenario. The missing-pin case
uses a fresh unpinned session; it is not a deleted-database reconstruction claim.

The source [Hermes artifact 16143562389](https://github.com/volcano-code/AetherOS/actions/runs/48007043679/artifacts/16143562389)
has verified ZIP SHA-256
`c8835f1728305fe341467952f28aa77ad86cd6ed656f0b7b8326bd1c44a36513`.
The browser, Docker/delivery and read-only HTTPS ZIPs were also independently
verified against GitHub's advertised digests. The
[evidence index](evidence/phase1-6-ci-evidence-2026-12-08.json) records both
workflow identities, all nine jobs, source artifact identities, report digests
and the six preserved reports. Package/compliance artifacts are indexed from
their metadata and passing jobs; the index does not claim they were downloaded.

Existing Chromium, Docker, delivery and HTTPS jobs retain their separate
evidence scopes. The new capability probe calls no model or provider and does
not establish full Hermes runtime admission. These reports belong to the
implementation commit above; later documentation commits do not rewrite them.

## Next development priority

The next admitted product increment is a bounded proposal path tied to a real
task source and independent evaluation. Its model input must remain untrusted;
generated edits must enter the existing exact review workflow. Only an audited
Hermes model/tool route should be enabled. General tool admission, user-facing
task intake, broader Skills/MCP/memory policy and multi-agent orchestration remain
separate staged work.
