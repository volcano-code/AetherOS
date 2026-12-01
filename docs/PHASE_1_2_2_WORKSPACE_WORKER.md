# Phase 1.2.2 — reviewed workspace edits through a Hermes tool worker

## What runs now

`WorkspaceTaskService` connects the existing `TaskOrchestrator`, action-bound
`DispatchGateway`, a one-shot subprocess and the real pinned Hermes
`ToolRegistry` to a concrete filesystem effect. A trusted host prepares one
existing text-file replacement, presents its diff, and submits an explicit owner
decision. The child only starts after the parent durably consumes the permit.

The proposal is host-prepared in this increment. No LLM generates it, and the
default `AIAgent` worker still has `enabled_toolsets=[]`. The dedicated tool
worker does not introduce a second Agent loop. It imports only the reviewed
registry seam and executes one fixed tool.

## Ownership and execution

| Component | Responsibility |
|---|---|
| `tasks/workspace.py` | Match task/Harness/worker identities; prepare the review; wait for approval; claim execution using snapshot-bound CAS; record task outcome |
| `effects/gateway.py` | Validate exact owner receipt and expiry; record intent/permit; consume authority before transport; settle or retain uncertainty |
| `workspaces/files.py` | Admit exact existing text paths; produce diff and byte digests; check old revision; perform scoped replacement |
| `integrations/hermes/workspace_client.py` | Launch one child with a bounded private-pipe protocol; enforce timeout/output limits; validate correlated result evidence; never retry |
| `integrations/hermes/workspace_worker.py` | Verify the exact Hermes pin; register only the fixed workspace tool; execute through real `ToolRegistry`; sanitize uncertainty before Hermes error normalization |
| `integrations/hermes/source.py` | Check exact upstream revision and clean checkout before importing it |

The approval receipt, permit and ledger path stay in the parent. The child
receives the workspace descriptor and exact approved operation over its private
stdin. There is no public worker listener or model-supplied root directory.
`registry-worker:<uuid>` is a host correlation label. It is not a native AIAgent
conversation ID and does not imply a session-store record. Execution events use
`execution_kind=workspace_tool` and `worker_session_id` to make that distinction
explicit; the existing dispatch scope's session field holds the same reference.

## Review and task state

1. Create a task with an immutable Harness digest.
2. Review the workspace capability manifest and pin it to this worker client.
3. `service.prepare(...)` validates the host workspace, captures the old file
   digest and replacement, and returns `WorkspaceTaskProposal` with a unified
   diff and a pending `approval_request`. The task becomes `WAITING_APPROVAL`.
   No child is launched and no target file is changed at this stage.
4. Submit a final owner decision to `service.execute(proposal, receipt)`.
   The decision must match the exact action digest. The service also verifies
   that the preview and display digests match the durable proposal evidence.
5. An approved task claims `RUNNING`, issues/consumes its one-shot permit and
   invokes the tool worker. A verified result completes the task. A definite
   pre-write conflict fails it. A denied decision cancels it without a permit
   or worker invocation.

A caller cannot replace a pending proposal, move it to another task, or reuse
its receipt with different contents. Both preparation and execution guard
their read/claim transitions against concurrent writers. In particular, a
second preparer cannot exploit the general `WAITING_APPROVAL -> RUNNING` state
transition to replace another preparer's review.

The ledger holds correlation metadata and digests, not the source text, new
contents or diff. The caller must retain the actual review in trusted artifact
storage to resume it later. Tests that reopen SQLite while retaining the
proposal/client prove that narrow behavior; they do not implement automatic
reconstruction of pending reviews or an authenticated approval web service.

## Workspace policy

The first tool is `aetheros_workspace_replace`. It accepts exactly:

```json
{
  "workspace_digest": "<SHA-256 of host workspace descriptor>",
  "edit": {
    "path": "src/main.py",
    "expected_sha256": "<SHA-256 of reviewed old bytes>",
    "replacement": "<complete approved UTF-8 text>"
  }
}
```

The host descriptor fixes the root directory, its device/inode, a workspace ID
and 1–128 explicit relative paths. Deserialization retains the approved root
identity rather than re-pinning a directory replaced after review.

The POSIX implementation supports only existing regular UTF-8 text files, each
at most 16 KiB. It rejects absolute/traversal/hidden/ambiguous paths, unlisted
files, symlink roots/components/targets, hardlinked targets, special files,
invalid text and stale revisions. It offers no creation, deletion, arbitrary
shell, source execution or network operation.

For a write it uses no-follow directory descriptors, a cooperative root lock,
bounded reads, a second digest/inode check, an exclusive temporary file, file
`fsync`, atomic replacement and directory `fsync`. Ordinary permission bits are
preserved; special permission bits are not copied. Temporary data is cleaned
up best-effort without undoing or retrying an uncertain replacement.

The host must provide an isolated workspace without hostile concurrent writers.
Directory descriptors and `flock` are not an OS sandbox and do not make
compare-and-replace atomic against arbitrary processes with the same filesystem
permissions. Container/backend isolation is a later prerequisite for running
untrusted code or test commands.

## Failure evidence and replay

| Situation | Effect and task behavior |
|---|---|
| Pending/wrong-owner/changed/expired receipt | Refuse before consuming authority; leave review pending |
| Owner denies the exact review | Cancel task; no permit or child |
| File changed since review | Definite pre-write rejection; preserve newer bytes; effect/task fail |
| Successful matched child result | Settle success and complete task |
| Timeout, crash, malformed output, wrong identity/digest | Conservatively retain UNKNOWN; no automatic retry |
| Replacement happened but directory sync failed | UNKNOWN; do not claim the file was untouched |
| Successful write acknowledgement is lost | UNKNOWN even when inspection observes new bytes; old permit cannot be reused |
| Ledger settlement unavailable | Durable dispatch-started remains non-replayable; explicit recovery required |

Task failure alone does not mean the file was unchanged. Operators inspect the
effect status and file evidence, stop or fence the previous worker, and then
reconcile explicitly. Observing the desired file bytes is useful evidence but
does not by itself prove which actor wrote them. No provider-level exactly-once
claim or automatic reconciliation is introduced here.

## Worker protocol and environment

The parent and child validate a closed protocol envelope with request/session,
schema, argument and workspace identities. Duplicate JSON keys, non-finite
numbers, extra responses, wrong digests and unexpected result shapes fail
closed. Known success evidence must match the exact path and before/after
digests of the requested replacement.

The child uses `-I -B`, a temporary profile/cwd and an explicit minimal
environment. Provider keys and host `PYTHONPATH` are not inherited. The transport
bounds stdin/stdout/stderr, discards diagnostic contents, and kills/reaps the
dedicated process group on timeout or interruption. A process boundary and
environment reduction do not replace an OS sandbox.

The worker explicitly loads only its installed `aetheros` package. It does not
add the host's entire `site-packages` directory to the child interpreter, so
unrelated host dependencies cannot shadow the separately prepared Hermes
environment through that bootstrap path.

The configured Python executable's symlink is deliberately preserved. Resolving
a virtual environment's `bin/python` to its base binary loses that environment's
dependencies. This increment fixes the same problem in `HermesRuntimeConfig`
and verifies the actual subprocess `sys.prefix` in a regression test.

## Reproduce and assess

The standard-library control-plane suite covers file policy, task lifecycle,
approval binding, concurrent claims, protocol failures and subprocess cleanup:

```bash
python -m unittest discover -s tests -v
```

In a separately prepared Python 3.14 registry environment with
`ruamel.yaml==0.18.16` and the exact submodule initialized:

```bash
bash scripts/verify_upstream_pin.sh
python scripts/aetheros_hermes_dispatch_probe.py
python scripts/aetheros_workspace_probe.py
```

The new probe uses temporary real files and the actual pinned registry in child
processes. It demonstrates one confirmed write, a revision conflict, and a
second actual write whose validated acknowledgement is intentionally discarded
by the test host. The latter must become UNKNOWN and refuse replay. Separate
transport tests exercise actual child timeout after mutation and process-group
cleanup. The probe never executes the edited source.

Cloud CI runs both probe scripts on Python 3.14, retains their separate JSON
reports, and runs the full contract suite on Python 3.12/3.13. The compatibility
artifact reports zero provider calls and `llm_generated_proposal=false`.

## Remaining work

- Authenticate and persist approvals, capability admission and review artifacts.
- Define isolated workspace provisioning and an OS/backend execution boundary.
- Carry reviewed proposals from a real Hermes Agent task into this service;
  audit/exclude all other model-visible and non-tool execution paths first.
- Add bounded validation/test execution, then a remote GitHub connector with
  provider-specific reconciliation and reviewable PR delivery.
- Add worker leases, durable workflow resumption and an operational recovery UI.

The current slice provides a real reviewed filesystem effect. It is not yet the
complete Issue-to-PR software-engineering Agent or the full Hermes upstream
runtime acceptance.
