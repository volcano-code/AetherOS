# Security policy

## Controlled execution

AetherOS is a control plane around Hermes Agent. It must not grant an agent broader authority than the connected runtime and authenticated principal already have.

## Current invariants

- The Event Ledger is a local tamper-evident hash chain, not tamper-proof storage.
- The ledger stores task/effect metadata and digests, not credentials, raw secrets, or unbounded tool arguments.
- A dispatch-started event consumes the one-shot permit before an external call. Uncertain effects become UNKNOWN and are never automatically replayed.
- AetherOS does not claim exactly-once semantics for arbitrary external APIs.
- The default AIAgent worker still exposes no model-visible tools. Inline, direct-MCP, connector, child-agent and non-tool host paths are not yet all governed.
- Capability manifests are declarations and trust/version metadata, not OS sandbox enforcement.
- Approval receipts are trusted-host data, not authentication.
- Workspace review artifacts contain old/new source text and diffs. The artifact store uses 0700 directories, 0600 files, bounded content, atomic writes and SHA-256 integrity checks, but does not encrypt content. Production hosts must use encrypted storage, service-account-only access, backups and retention/deletion controls.
- Artifact SHA-256 detects accidental corruption/mismatch; it does not defend against an attacker who can rewrite both artifact and ledger.
- Preparation fsyncs a private artifact before atomically committing task/effect/reference/WAITING_APPROVAL facts. A failed ledger commit can leave an unreferenced artifact, never an authorized dispatch. The filesystem and SQLite are not a shared transaction.
- Exact owner decisions include the request ID and cannot be overwritten by a later receipt. Execute revalidates current capability admission, artifact identity, task state and fresh effect state before claiming the task.
- Fresh-process reopening requires an independently supplied expected WorkspaceSpec, preserving its original device/inode, and current host-reviewed capability admission. Stored evidence does not grant trust or authentication.
- Pending-review restoration accepts only WAITING_APPROVAL tasks with an unpermitted INTENT_RECORDED effect. The separate operational recovery path fences interrupted RUNNING/uncertain executions and records observations; it never dispatches them again.
- Workspace ownership is bound to task/execution/effect/action, owner UUID and a monotonic epoch. Lease expiry is liveness evidence, not proof that a process stopped. Heartbeats and effect/task transitions compare the original ownership snapshot before committing.
- Production workspace protocol v2 requires an exact fence descriptor. The worker checks the permanent gate while holding the same root-directory flock that revocation acquires, including immediately before rename. A successful, synced revocation is the write-exclusion boundary; a busy lock is not successful fencing.
- Close the old gate before releasing ownership. Revoking a gate that has not been activated creates a tombstone, preventing a paused old host from activating it later. File revocation is not rolled back when a subsequent Ledger commit fails.
- Recovery records before/after/both/conflict/unavailable observations without inferring execution outcomes from file bytes. After operational recovery, an UNKNOWN effect can be reconciled only with explicit trusted-operator evidence; its original FAILED/unknown task history is retained.
- The workspace tool only replaces existing allowlisted text files under a host-pinned root. It does not execute edited source or arbitrary shell commands. A dedicated process is not an OS sandbox.
- The host must provide an isolated workspace without hostile same-permission writers. These gates cover cooperating local POSIX workspace workers, not arbitrary commands, hostile same-UID code, remote filesystems or every Hermes tool path.
- Keep live workspace descriptors, review files, fencing tombstones and Ledger history consistent across restarts and backups. Do not delete/rearm gates or recapture replacement directory identities to migrate running workers. The service does not implement retention cleanup, encryption or key rotation.
- Session learning cannot automatically publish a global Playbook. Cross-task promotion requires independent evaluation and human approval.
- RSI candidates are restricted to declarative Harness/Playbook data. They cannot modify runtime/control-plane source code, model weights, security policy, approval rules or permission boundaries. Reviewed software-engineering task edits are a separate, explicitly scoped capability.

## Threat model to implement

- Prompt injection in retrieved content and tool outputs.
- Malicious or compromised MCP servers and Skills.
- Cross-user and cross-session data leakage.
- Memory poisoning and stale/conflicting memory.
- Unauthorized tool invocation and privilege escalation.
- Replay, duplicate execution, and task-resumption bugs.
- Secret exposure in logs, traces, event payloads, review artifacts and evaluation datasets.
- SQLite tampering, event deletion, sequence gaps and concurrent writers.
- Crash between durable dispatch-started and external effect settlement.
- Review artifact tampering, unauthorized artifact reads, stale retention and backup leakage.

## Reporting

Do not publish exploitable vulnerabilities or secrets in public issues. Use GitHub's private vulnerability reporting for security-sensitive findings.
