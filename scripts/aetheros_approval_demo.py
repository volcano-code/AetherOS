#!/usr/bin/env python3
"""A private synthetic workspace for the authenticated approval console.

This host uses the production review, credential and inbox services. Its worker
client deliberately rejects execution: the demo cannot run Hermes, Docker or a
GitHub writer. Only reviewed decisions are recorded. Never point it at a real
project directory or use its fixture capability admission as production policy.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import stat
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.approvals.adapters import WorkspaceApprovalAdapter  # noqa: E402
from aetheros.approvals.cli import open_credentials, write_private_token  # noqa: E402
from aetheros.approvals.credentials import ApprovalCredentials  # noqa: E402
from aetheros.approvals.service import ApprovalInbox  # noqa: E402
from aetheros.approvals.web import ApprovalWebApp  # noqa: E402
from aetheros.capabilities import CapabilityRegistry  # noqa: E402
from aetheros.delivery import DeliveryArtifactStore  # noqa: E402
from aetheros.harness import HarnessSpec  # noqa: E402
from aetheros.ledger import SQLiteEventStore  # noqa: E402
from aetheros.security.approval import ApprovalRequest, decide  # noqa: E402
from aetheros.tasks import TaskOrchestrator  # noqa: E402
from aetheros.tasks.workspace import WorkspaceTaskService  # noqa: E402
from aetheros.tasks.workspace_review_store import WorkspaceReviewStore  # noqa: E402
from aetheros.workspaces.files import ScopedWorkspace, WorkspaceSpec  # noqa: E402

CONFIGURATION_ID = "9f54b7a9-54e8-499f-9cf8-7e008d36f5de"
ALICE = "demo:alice"
BOB = "demo:bob"
XSS_SENTINEL = '<img src=x onerror="window.__aetherosXss=true">'
BEFORE = '# SYNTHETIC_APPROVAL_SOURCE\n# ' + XSS_SENTINEL + '\ndef add(a, b):\n    return a - b\n'
AFTER = '# SYNTHETIC_APPROVAL_SOURCE\n# ' + XSS_SENTINEL + '\ndef add(a, b):\n    return a + b\n'
CASES = (
    ("approve", ALICE, "calculator.py", "审阅加法修复：合成示例，仅记录决定"),
    ("deny", ALICE, "formatter.py", "审阅另一项修改：演示拒绝，保留原文件"),
    ("other", BOB, "private.py", "BOB_PRIVATE_REVIEW_SENTINEL"),
)


def _write_private(path: Path, content: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8", closefd=False) as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
    finally:
        os.close(descriptor)


def _private_file(path: Path) -> None:
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != 0o600 or info.st_uid != os.geteuid()):
        raise ValueError("demo_private_file_required")


class ReviewOnlyClient:
    """An explicit demo fixture that cannot dispatch an approved operation."""

    def __init__(self, workspace: WorkspaceSpec, session_id: str, marker: Path):
        self.workspace = workspace
        self.session_id = session_id
        self.marker = marker

    def invoke(self, *_args, **_kwargs):
        # Persist an attempted call across the server process boundary so the
        # integration probe cannot mistake a rejected dispatch for no dispatch.
        _write_private(self.marker, "execution_attempted\n")
        raise RuntimeError("demo_execution_disabled")


@dataclass
class DemoHost:
    root: Path
    store: SQLiteEventStore
    tasks: TaskOrchestrator
    service: WorkspaceTaskService
    credentials: ApprovalCredentials
    inbox: ApprovalInbox
    configuration: dict

    @property
    def reviews(self) -> dict[str, str]:
        return {item["key"]: item["review_id"] for item in self.configuration["reviews"]}

    def close(self) -> None:
        self.store.close()


def build_demo_host(data_dir: Path, *, initialize: bool = False) -> DemoHost:
    """Open an exact persistent demo host; initial creation is explicit.

    The configuration pins the original workspace directory identity and worker
    correlation. A missing configuration beside an existing database is a partial
    initialization, not a reason to invent replacement reviews or credentials.
    """
    root = Path(data_dir).expanduser().absolute()
    if ".." in root.parts:
        raise ValueError("demo_path_must_be_canonical")
    # Reuse the existing private-directory implementation, including no-follow
    # ancestors and owner/mode checks; it never trusts an editable workspace.
    configuration_store = DeliveryArtifactStore(root / "host-configuration")
    database = root / "ledger.sqlite"
    marker = root / "worker-invocation-attempt"
    inbox_artifacts = DeliveryArtifactStore(root / "inbox-artifacts")
    review_artifacts = WorkspaceReviewStore(root / "workspace-reviews")
    if initialize:
        if database.exists() or database.is_symlink():
            raise ValueError("demo_already_initialized_or_partial")
        workspace_root = root / "workspace"
        workspace_root.mkdir(mode=0o700)
        for _, _, filename, _ in CASES:
            _write_private(workspace_root / filename, BEFORE)
        workspace = WorkspaceSpec(workspace_root, tuple(case[2] for case in CASES), "approval-demo")
        configuration = {
            "version": 1,
            "workspace": workspace.to_dict(),
            "session_id": "registry-worker:" + str(uuid4()),
            "reviews": [],
            "credential_ids": {},
        }
    else:
        configuration = configuration_store.load(CONFIGURATION_ID).to_dict()
        if set(configuration) != {"version", "workspace", "session_id", "reviews", "credential_ids"}:
            raise ValueError("invalid_demo_configuration")
        if configuration["version"] != 1:
            raise ValueError("invalid_demo_configuration")
        workspace = WorkspaceSpec.from_dict(configuration["workspace"])
        if (workspace.root != root / "workspace" or workspace.workspace_id != "approval-demo"
                or workspace.allowed_paths != tuple(sorted(case[2] for case in CASES))):
            raise ValueError("demo_workspace_configuration_changed")
        ScopedWorkspace(workspace).validate_identity()
        _private_file(database)
    store, credentials = open_credentials(root)
    try:
        tasks = TaskOrchestrator(store, actor_id="aetheros:approval-demo-host")
        client = ReviewOnlyClient(workspace, configuration["session_id"], marker)
        capabilities = CapabilityRegistry()
        manifest = workspace.manifest
        digest = "sha256:" + manifest.digest
        capabilities.review(manifest, approval=decide(
            ApprovalRequest("demo-capability", "demo:host", digest),
            actor_id="demo:host", action_digest=digest, approve=True,
        ))
        capabilities.pin(client.session_id, manifest)
        service = WorkspaceTaskService(tasks, client, capabilities, review_store=review_artifacts)
        inbox = ApprovalInbox(store, credentials, inbox_artifacts, {"workspace-demo": WorkspaceApprovalAdapter(service)})
        if initialize:
            harness = HarnessSpec("approval-console-demo", "Review only; execution is unavailable in this demo.")
            for key, owner, filename, goal in CASES:
                task_id = str(uuid4())
                tasks.create_task(user_id=owner, goal=goal, harness=harness, task_id=task_id)
                proposal = service.prepare(
                    task_id, harness=harness, path=filename, replacement=AFTER,
                    expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                )
                review_id = inbox.register("workspace-demo", task_id)
                configuration["reviews"].append({
                    "key": key, "owner_id": owner, "path": filename, "task_id": task_id,
                    "review_id": review_id, "effect_id": proposal.action.effect_id,
                })
            for label, owner in (("alice", ALICE), ("bob", BOB)):
                grant = credentials.issue(owner, ttl_seconds=3600)
                configuration["credential_ids"][label] = grant.credential_id
                try:
                    write_private_token(root / (label + ".token"), grant.token)
                except BaseException:
                    credentials.revoke(grant.credential_id)
                    raise
            configuration_store.save(CONFIGURATION_ID, configuration)
        else:
            if len(configuration["reviews"]) != len(CASES):
                raise ValueError("invalid_demo_review_catalog")
            for record, (key, owner, filename, _) in zip(configuration["reviews"], CASES):
                task = tasks.get_task(record["task_id"])
                if (record["key"] != key or record["owner_id"] != owner or record["path"] != filename
                        or task is None or task.user_id != owner):
                    raise ValueError("demo_task_binding_changed")
        return DemoHost(root, store, tasks, service, credentials, inbox, configuration)
    except BaseException:
        store.close()
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("init", "serve"))
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("port must be between 1024 and 65535")
    host = None
    try:
        host = build_demo_host(args.data_dir, initialize=args.command == "init")
        if args.command == "init":
            print(json.dumps({
                "status": "initialized", "synthetic_workspace": True,
                "execution_enabled": False, "reviews": len(host.reviews),
                "alice_token_file": str(host.root / "alice.token"),
                "bob_token_file": str(host.root / "bob.token"),
                "credential_lifetime_seconds": 3600,
                "url": f"http://127.0.0.1:{args.port}",
            }, sort_keys=True))
            return 0
        import uvicorn

        origin = f"http://127.0.0.1:{args.port}"
        app = ApprovalWebApp(host.inbox, origin=origin, allow_loopback_http=True)
        uvicorn.run(
            app, host="127.0.0.1", port=args.port, access_log=False,
            proxy_headers=False, server_header=False, limit_concurrency=32,
            timeout_keep_alive=5,
        )
        return 0
    except Exception as error:
        # Never serialize a source-bearing proposal, bearer token or driver log.
        print(json.dumps({"status": "blocked", "error_type": type(error).__name__,
                          "code": "demo_host_unavailable"}), file=sys.stderr)
        return 1
    finally:
        if host is not None:
            host.close()


if __name__ == "__main__":
    raise SystemExit(main())
