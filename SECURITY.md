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
- Review restoration currently accepts only WAITING_APPROVAL tasks. RUNNING, DISPATCH_STARTED and UNKNOWN states require worker fencing and explicit reconciliation, never blind replay.
- The workspace tool only replaces existing allowlisted text files under a host-pinned root. It does not execute edited source or arbitrary shell commands. A dedicated process is not an OS sandbox.
- The host must provide an isolated workspace without hostile same-permission writers.
- Session learning cannot automatically publish a global Playbook. Cross-task promotion requires independent evaluation and human approval.
- No agent may autonomously modify security policy, approval rules, permission boundaries, source code or model weights without the applicable reviewed workflow.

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
