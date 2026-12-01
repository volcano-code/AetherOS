# Security policy

## Controlled execution

AetherOS is a control plane around Hermes Agent. It must not grant an agent broader authority than the connected runtime and authenticated principal already have.

## Phase 0 / Phase 0.3 invariants

- The current Event Ledger is a local tamper-evident hash chain, not tamper-proof storage. An attacker able to rewrite the complete database and hashes can defeat local verification.
- The Event Ledger stores task/effect metadata and digests, not credentials, raw secrets, or unbounded tool arguments.
- A dispatch-started event consumes the one-shot permit before an external call. If the outcome is uncertain, the effect becomes UNKNOWN and must not be automatically replayed.
- AetherOS does not claim exactly-once semantics for arbitrary external APIs. Use provider idempotency keys and reconciliation where available.
- The Effect Coordinator is wired into explicitly admitted synchronous registry handlers and tested offline against pinned Hermes source. The default Agent worker still exposes no tools; inline, direct-MCP, connector, child-agent and non-tool host paths are not protected by that narrow adapter.
- Capability manifests are declarations and trust/version metadata. They are not OS sandbox enforcement and do not isolate arbitrary in-process plugin code.
- Capability Registry persistence and authenticated principal integration are not complete in this phase.
- Dispatch identity and approval receipts are supplied by a trusted host. Capability review is rechecked per dispatch, but receipt objects are not authentication and in-process checks are not protection against malicious Python. Registry configuration must be frozen before concurrent calls.
- Task recovery requires the host to stop or fence the previous worker first; a RUNNING record alone does not prove the worker is dead.
- The workspace tool only replaces existing allowlisted text files under a host-pinned root. No-follow descriptors, revision checks and cooperative locks do not isolate hostile same-permission writers. The child executes no edited source or arbitrary shell command. A dedicated process/minimal environment is not an OS sandbox.
- Workspace authorization and ledger remain in the parent. Child protocol failure or lost acknowledgement after dispatch is UNKNOWN, including when the file already contains new bytes. Task failure must not be interpreted as proof of no filesystem change.
- Session learning cannot automatically publish a global Playbook. Cross-task promotion requires independent evaluation and explicit human approval.
- No agent may autonomously modify Python source, model weights, security policy, approval rules, or permission boundaries.
- Harness and Playbook candidates are declarative data; candidate content is never executed as code by the RSI evaluator.

## Threat model to implement

- Prompt injection in retrieved content and tool outputs.
- Malicious or compromised MCP servers and Skills.
- Cross-user and cross-session data leakage.
- Memory poisoning and stale/conflicting memory.
- Unauthorized tool invocation and privilege escalation.
- Replay, duplicate execution, and task-resumption bugs.
- Secret exposure in logs, traces, event payloads, and evaluation datasets.
- SQLite tampering, event deletion, sequence gaps, and concurrent writers.
- Crash between durable dispatch-started and external effect settlement.

## Reporting

Do not publish exploitable vulnerabilities or secrets in public issues. Use GitHub's private vulnerability reporting for security-sensitive findings.
