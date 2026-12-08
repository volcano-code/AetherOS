# ADR 0005 — Persist capability generations and guard admission atomically

Status: Accepted for Phase 1.6.

## Context

The existing capability registry keeps exact-manifest reviews and session pins
in memory. A restarted workspace host must supply admission again. This makes
authority recovery dependent on startup code and gives separate hosts no shared
revocation ordering. Manifest equality alone cannot distinguish an old grant
from a later regrant of the same bytes or a session that migrated A → B → A.

## Decision

Add an explicit `DurableCapabilityRegistry` alongside the legacy in-memory
registry. Store owner-scoped trust, pin and operation histories in the Event
Ledger and complete manifests in the existing private immutable artifact store.
No permission text is required in the Ledger. Strict reads verify schemas,
artifact content, identities, histories and current authority without caching a
process-local authorization decision.

Return an immutable `CapabilitySnapshot` with the exact pin, owner, trust/pin
generation binding digest and stream-head guards. Bind that digest into a new
dispatch identity version. A new grant or migration cannot make an old action
match. Require explicit migration approval over owner, session, prior pin head
and target trust grant. Do not recreate a pin while restoring durable reviews.

Use the same host Ledger connection for capability and consuming service
transactions. Merge capability heads into prepare, decision, claim, permit and
consumption compare-and-swap guards. Another process may use its own connection;
the SQLite transaction orders its revoke relative to admission. Keep capability
administration in the trusted host; the existing approval HTTP surface gains no
grant, migration or execution route.

Separate admission from ownership guards. Admission is required for new
execution and rechecked before handler entry. Once consumption has committed,
record settlement or UNKNOWN under the original ownership guard even if the
capability has since been revoked. The workspace's separate fencing protocol
continues to determine cooperative file-write exclusion.

## Consequences

Restart no longer needs a new authority decision. Revoke-before-consume prevents
new dispatch even when revocation occurs after an earlier application check.
Identical-manifest regrants and A → B → A migration cannot revive old actions.
An already consumed action remains in flight and non-replayable; capability
revocation alone is not cancellation or proof of absent side effects.

The default in-memory implementation remains compatible and explicitly weaker.
Old action digests and review artifacts stay unchanged; durable mode cannot
silently adopt an unbound legacy review. This phase covers existing workspace
and narrow registry consumers, not Docker/GitHub policy lifecycle or the full
Hermes runtime. The trusted host, service account, SQLite file and private store
remain authority boundaries. Encryption and operational retention remain open.

## Validation

Deterministic tests use independent SQLite connections and inject revocation
at the actual guarded append boundaries. The cloud probe uses fresh producer,
consumer and revoker processes and requires the real pinned Hermes worker.
See [Phase 1.6 implementation and evidence](../PHASE_1_6_DURABLE_CAPABILITY_ADMISSION.md).
