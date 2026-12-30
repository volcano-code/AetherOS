#!/usr/bin/env python3
"""Local Issue workbench. Run serve and worker as separate processes."""

from __future__ import annotations

import argparse
import http.client
import json
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.approvals.cli import open_credentials, write_private_token  # noqa: E402
from aetheros.approvals.web import ApprovalWebApp  # noqa: E402
from aetheros.integrations.hermes.source import verify_hermes_checkout  # noqa: E402
from aetheros.workbench.host import HERMES, Workbench, initialize  # noqa: E402
from aetheros.workbench.queue import TERMINAL  # noqa: E402


def provision(args, token_file, *, resume=False):
    verify_hermes_checkout(HERMES)
    agent = getattr(args, "agent", False)
    local_model = agent or getattr(args, "local_qwen", False)
    existing = resume and args.data_dir.is_dir()
    if not existing:
        args.data_dir.mkdir(mode=0o700)
    store, credentials = open_credentials(args.data_dir)
    with store:
        if existing:
            profile = Workbench(args.data_dir, credentials).config
            if (agent != ("agent" in profile) or local_model != ("local_model" in profile) or args.image_id != profile["image_id"] or args.test_image_id != profile["test_image_id"]
                    or str(args.hermes_python.expanduser().absolute()) != profile["hermes_python"]):
                raise ValueError("profile changed")
        else:
            initialize(credentials, image_id=args.image_id, test_image_id=args.test_image_id,
                       hermes_python=args.hermes_python, local_model=local_model, agent=agent)
        grant = credentials.issue("demo:operator", ttl_seconds=3600)
        try:
            write_private_token(token_file, grant.token)
        except BaseException:
            credentials.revoke(grant.credential_id)
            raise
        return {"status": "initialized", "mode": "offline", "owner": grant.owner_id,
                "credential_id": grant.credential_id, "expires_at": grant.expires_at.isoformat()}


def serve(host, port, feedback_repos=None, repositories=(), *, test_dependencies=(), vector_cache=None, contracts=()):
    import uvicorn

    origin = f"http://127.0.0.1:{port}"
    live = None
    if feedback_repos is not None:
        from aetheros.workbench.repair_live import RepairLive
        live = RepairLive(host.inbox.credentials, feedback_repos)
    projects = None
    if repositories:
        from aetheros.workbench.local_jobs import LocalJobs
        projects = LocalJobs(host.queue, repositories, test_dependencies=test_dependencies,
                             vector_cache=vector_cache, contracts=contracts)
    app = ApprovalWebApp(host.inbox, origin=origin, allow_loopback_http=True, workflows=host.queue,
                         repair_live=live, projects=projects)
    uvicorn.run(app, host="127.0.0.1", port=port, access_log=False, proxy_headers=False,
                server_header=False, loop="asyncio", http="h11", ws="none",
                limit_concurrency=32, timeout_keep_alive=5)


def run_worker(host):
    from aetheros.workbench.worker import Worker
    from scripts.ci.github_fixture import GitHubFixture

    verify_hermes_checkout(HERMES)
    worker = Worker(host, GitHubFixture)
    stopped = Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stopped.set())
    while not stopped.is_set():
        changed = False
        for job in host.queue.list_jobs():
            if stopped.is_set():
                return
            if job["status"] not in TERMINAL:
                changed |= worker.step(job["id"])
        stopped.wait(0.01 if changed else 0.4)


def supervise(root, port, secret, feedback_repos=None, repositories=(), *,
              test_dependencies=(), vector_cache=None, contracts=()):
    """One-command local demo. Close both children when either stops."""
    stopped = Event()
    processes = []
    previous = {sig: signal.signal(sig, lambda *_: stopped.set())
                for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        server_args = ["--port", str(port)]
        for spec in repositories:
            server_args.extend(["--repository", spec])
        for spec in test_dependencies:
            server_args.extend(["--test-dependency", spec])
        for spec in contracts:
            server_args.extend(["--delivery-contract", spec])
        if vector_cache is not None:
            server_args.extend(["--vector-cache", str(vector_cache)])
        if feedback_repos is not None:
            server_args.extend(["--feedback-repos", str(feedback_repos)])
        for role, options in [("serve", server_args), ("worker", [])]:
            processes.append(subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve()), role, "--data-dir", root, *options],
                stdin=subprocess.DEVNULL, start_new_session=True,
            ))
        ready = False
        deadline = time.monotonic() + 30
        while not stopped.wait(0.2):
            if any(child.poll() is not None for child in processes):
                raise RuntimeError("workbench child stopped")
            if ready:
                continue
            if time.monotonic() > deadline:
                raise TimeoutError("loopback server did not start")
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
            try:
                connection.request("GET", "/")
                ready = connection.getresponse().status == 200
            except (OSError, http.client.HTTPException):
                continue
            finally:
                connection.close()
            if ready and processes[0].poll() is None:
                print(f"打开 http://127.0.0.1:{port} ，从以下私有文件复制登录凭据（1 小时有效）", flush=True)
                print(secret, flush=True)
                print("按 Ctrl+C 停止工作台并撤销该凭据。保留任务记录。", flush=True)
    finally:
        for child in processes:
            if child.poll() is None:
                child.terminate()
        # Let active Docker work finish and persist its outcome.
        for child in processes:
            child.wait()
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def demo(args):
    # Fail before issuing a credential or launching an executor on a busy port.
    with socket.socket() as check:
        check.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        check.bind(("127.0.0.1", args.port))
    with TemporaryDirectory(prefix="aetheros-login-") as tmp:
        secret = Path(tmp) / "token"
        metadata = provision(args, secret, resume=True)
        try:
            if args.repository:
                supervise(args.data_dir, args.port, secret, args.feedback_repos, args.repository,
                          test_dependencies=args.test_dependency, vector_cache=args.vector_cache,
                          contracts=args.delivery_contract)
            elif args.feedback_repos is None:
                supervise(args.data_dir, args.port, secret)
            else:
                supervise(args.data_dir, args.port, secret, feedback_repos=args.feedback_repos)
        finally:
            store, credentials = open_credentials(args.data_dir)
            with store:
                credentials.revoke(metadata["credential_id"])


# Keep this list import-free so the check can identify an omitted worker module.
PROJECT_WORKERS = (
    "scripts/aetheros_vector_worker.py",
    "scripts/aetheros_bge_worker.py",
    "scripts/ci/paired_bge.py",
    "aetheros/history/eleven_worker.py",
    "aetheros/history/fourteen_worker.py",
    "aetheros/integrations/hermes/qwen_worker.py",
)


def check_project_files():
    """Optional packaging check. Never start Docker, issue credentials or change permissions."""
    import stat

    from scripts.ci import build_retrieval

    issues = {}
    for name in (*PROJECT_WORKERS, *build_retrieval.SOURCES):
        path = ROOT / name
        try:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                issues[name] = "not_regular"
            elif name in PROJECT_WORKERS:
                # Default read-only containers run as 65532:65532, without extra groups.
                bit = stat.S_IROTH
                if info.st_uid == 65532:
                    bit = stat.S_IRUSR
                elif info.st_gid == 65532:
                    bit = stat.S_IRGRP
                if not info.st_mode & bit:
                    issues[name] = "container_read_permission"
            else:
                with path.open("rb"):
                    pass
        except FileNotFoundError:
            issues[name] = "missing"
        except OSError:
            issues[name] = "unreadable"
    return dict(scope="project_files_only", issues=issues,
                mcp_sha256=None if issues else build_retrieval.source_digest())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    unified = commands.add_parser("repair", help="Open R5-04 local approval console")
    unified.add_argument("config")
    commands.add_parser("check-project-files",
                        help="Check packaged project workers and MCP source files offline")
    init = commands.add_parser("init", help="Create a new private state directory and token")
    init.add_argument("--token-file", type=Path, required=True)
    local = commands.add_parser("demo", help="Initialize or resume and run both local processes")
    for command in (init, local):
        command.add_argument("--agent", action="store_true", help="isolated Qwen with read-only MCP")
        command.add_argument("--local-qwen", action="store_true",
                             help="pin local CPU Qwen3 for this new workbench, with no cloud fallback")
        command.add_argument("--image-id", required=True)
        command.add_argument("--test-image-id", required=True)
        command.add_argument("--hermes-python", type=Path, default=Path(sys.executable))
    web = commands.add_parser("serve", help="Serve the authenticated workbench on loopback")
    for command in (web, local):
        command.add_argument("--port", type=int, default=8765)
        command.add_argument("--repository", action="append", default=[], metavar="PATH[::SHA]",
                             help="allow the local operator to inspect a trusted Git snapshot and request offline edits")
        command.add_argument("--test-dependency", action="append", default=[], metavar="PATH::SHA",
                             help="pinned src-layout Git package or private FILE::sha256:DIGEST test bundle")
        command.add_argument("--delivery-contract", action="append", default=[], metavar="FILE::sha256:HASH",
                             help="opt in to separately approved native acceptance for a pinned parent")
        command.add_argument("--vector-cache", type=Path,
                             help="optional private SQLite file for local BGE function embeddings")
        command.add_argument("--feedback-repos", type=Path,
                             help="enable local R4-09 runs under this fixed parent of ComfyUI and AutoResearchClaw")
    worker = commands.add_parser("worker", help="Poll this host's ledger and execute approved actions")
    for command in (init, web, worker, local):
        command.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command in ("demo", "serve"):
        if (len(args.delivery_contract) > 8 or any(
                not re.fullmatch(r".+::sha256:[0-9a-f]{64}", pin) for pin in args.delivery_contract)):
            parser.error("pin each native acceptance contract by SHA-256")
        if (args.test_dependency or args.vector_cache or args.delivery_contract) and not args.repository:
            parser.error("test settings and embeddings require --repository")
        if len(args.test_dependency) > 4 or any(
                not re.fullmatch(r".+::(?:[0-9a-f]{40}|sha256:[0-9a-f]{64})", dep) for dep in args.test_dependency):
            parser.error("use up to four test dependencies pinned by commit or bundle SHA-256")
    if args.command in ("demo", "serve") and not 1024 <= args.port <= 65535:
        parser.error("port must be between 1024 and 65535")
    try:
        if args.command == "repair":
            from scripts.aetheros_unified import main as unified_main
            return unified_main(["web", args.config])
        if args.command == "check-project-files":
            result = check_project_files()
            print(json.dumps(result))
            return int(bool(result["issues"]))
        if args.command == "init":
            print(json.dumps(provision(args, args.token_file)))
        elif args.command == "demo":
            demo(args)
        else:
            if not args.data_dir.is_dir():
                raise ValueError("missing state")
            store, credentials = open_credentials(args.data_dir)
            with store:
                host = Workbench(args.data_dir, credentials)
                if args.command == "serve":
                    serve(host, args.port, args.feedback_repos, args.repository,
                          test_dependencies=args.test_dependency, vector_cache=args.vector_cache,
                          contracts=args.delivery_contract)
                else:
                    run_worker(host)
        return 0
    except Exception as error:
        print(json.dumps({"status": "blocked", "stage": args.command,
                          "error_type": type(error).__name__}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
