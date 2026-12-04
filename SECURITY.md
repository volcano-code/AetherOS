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
- Isolated tests require a separate exact owner decision after the source edit has durably completed. Its approval binds the file snapshot, Harness, immutable runtime image ID, fixed command and resource policy; edit approval does not authorize tests.
- Only explicitly allowed files enter an independent read-only test snapshot. The Docker container receives its tree, not the host workspace, private manifest, Ledger, approval, evidence store, Docker socket or host credentials.
- The Docker backend requires a local Linux daemon, cgroup v2 resource support and default seccomp. It inspects the created container's effective configuration before starting it: non-root, read-only rootfs/source, network none, no capabilities/new privileges, bounded CPU/memory/PIDs, private tmpfs, no image healthcheck/implicit volumes, and disabled daemon logging. Host and image environment values are not inherited.
- Runtime-image contents and the Docker daemon/kernel remain trusted. Immutable backend configuration and action-bound image IDs do not make an arbitrary image trustworthy. CI records its resolved base digest and image ID; a discovery tag is not a durable image-admission decision.
- Test timeouts depend on the live host supervisor. A host crash or daemon outage can leave a container running within its resource limits. UNKNOWN attempts cannot restore/replay or adopt a same-name container; operators must inspect the exact recorded identity. This phase does not implement crash-independent deadlines or automatic orphan cleanup.
- A passed test run requires zero command exit and confirmed container termination/removal. Exit zero is not proof that a test suite is honest, complete, or contains any tests. Test output is untrusted data; future displays must escape it, never interpret it as markup or instructions.
- Test reports are immutable private plaintext artifacts, bounded and verified against Ledger digests. Results describe only the snapshot's explicit file set and runtime/policy, not later source contents or an entire repository commit. If result persistence/settlement is uncertain, the run stays UNKNOWN and is not automatically retried.
- GitHub delivery requires a separate exact owner decision after settled passed tests. It binds numeric repository identity and name, the reviewed parent, exact expected Git tree/commit, sole replacement path, UUID-derived new branch, PR title/body, draft status and test-evidence digest. The remote parent must match every tested file; only the reviewed edited file may differ, and its new bytes must equal the tested snapshot. Unrelated repository files are preserved but are not certified by the subset tests.
- The connector has a fixed GitHub.com HTTPS origin and explicit in-memory credential injection. It does not discover environment credentials, use ambient proxies, follow redirects, or automatically retry requests. Credentials are absent from policy descriptors, repr and Ledger data. Responses and per-socket timeouts are bounded; this is not a crash-independent or whole-operation wall deadline. Injected transports and the host account remain trusted.
- Approved delivery admits only create-blob, create-tree, create-commit, create-new-ref and create-draft-PR operations. The finite sequence is one consumed macro-effect, with durable before/after progress records. Existing refs are rejected, not adopted or overwritten. Ref update/force, PR update/merge, comments, review requests, deletion and automatic rollback are not admitted. Partial object/branch/PR creation may remain after UNKNOWN.
- GitHub provides no atomic transaction across base/head checks and PR creation. Both refs can move between observations, including after the last pre-PR check; an unexpected draft PR may already exist when postchecks detect drift. Immutable Git object identity pins intended content, not permanent mutable-ref state. A trusted repository, controlled writers and provider branch policy remain deployment assumptions. Creating a branch/PR can invoke repository-configured CI or notifications; the delivery approval covers the exact proposed remote action.
- Delivery reviews and results use separate pinned private stores with canonical, immutable artifacts bounded to 2 MiB each. Source, commit and PR text remain outside the Ledger; progress/result metadata is a closed schema. Artifacts are plaintext and can include sensitive repository contents. Size limits can reject otherwise valid larger test snapshots; no truncation is used to admit them.
- A lost response, callback persistence failure, changed policy or uncertain final settlement makes delivery UNKNOWN and non-replayable. Read-only `observe` can report matched/absent/diverged/unknown without settling the original effect. Absence does not prove an outstanding request will never complete; a match establishes current state, not causal ownership. No automatic cleanup, retry or new approval is created from an observation. One-shot protection is per run, not semantic deduplication of separately approved new runs.
- Pending delivery restoration and historical result reads make no provider calls. A saved remote publication with uncertain local finalization remains an UNKNOWN workflow even if its Effect Kernel settlement succeeded. Success requires exact publication identity and complete mutation-journal evidence; that journal is hash-bound and CAS-guarded with the result.
- CI retains read-only GitHub permissions. It verifies real provider reads and separately exercises writes against an explicitly simulated GitHub peer backed by real Git objects. These checks do not establish live product PR creation, authenticated end-user approval, full Issue intake or a live model benchmark.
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
