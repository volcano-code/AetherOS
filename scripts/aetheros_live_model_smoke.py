#!/usr/bin/env python3
"""Local opt-in, potentially billable. Synthetic addition only, no edit or tools."""

from __future__ import annotations

import argparse
import asyncio
from functools import partial
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tomllib
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.harness import HarnessSpec  # noqa: E402
from aetheros.integrations.hermes.completion import (  # noqa: E402
    LIVE_ENDPOINT, MAX_PROVIDER_BYTES, ProposalBudget, Provider,
)
from aetheros.integrations.hermes.proposal_runtime import DockerProposalRuntime  # noqa: E402
from aetheros.ledger import SQLiteEventStore  # noqa: E402
from aetheros.tasks import TaskOrchestrator  # noqa: E402
from aetheros.tasks.openai_smoke import OpenAIProvider, propose_openai  # noqa: E402
from aetheros.tasks.proposal_run import propose  # noqa: E402
from scripts.aetheros_model_probe import context_for  # noqa: E402

KEY_NAME = "AETHEROS_LIVE_DEEPSEEK_KEY"
ENDPOINTS = {"openai": OpenAIProvider.endpoint, "deepseek": LIVE_ENDPOINT}


def _post(body, key, *, service="deepseek"):
    # Fixed HTTPS origin. No redirect following, HTTP proxy from env or retries.
    target = urlsplit(ENDPOINTS[service])
    connection = HTTPSConnection(target.hostname, timeout=20)
    try:
        connection.request("POST", target.path, body, {
            "Content-Type": "application/json", "Authorization": "Bearer " + key,
        })
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError("provider status")
        return response.read(MAX_PROVIDER_BYTES + 1)
    finally:
        connection.close()


def _read_key(path):
    """Explicit local TOML overrides the environment, including on failure."""
    if path is None:
        return os.environ.get(KEY_NAME)
    try:
        if path.is_symlink() or path.resolve().is_relative_to(ROOT):
            return None
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(path, flags), "rb") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & 0o077 or info.st_nlink != 1 or info.st_size > 4096):
                return None
            config = tomllib.loads(stream.read(4097).decode("utf-8"))
        key = config.get("api_key")
        if (set(config) == {"api_key"} and isinstance(key, str) and 1 <= len(key) <= 512
                and key.isascii() and key.isprintable() and not any(c.isspace() for c in key)):
            return key
    except (OSError, ValueError, RuntimeError):
        pass
    return None


async def _one_post(body, *, key, service):
    # Separate host client so the wall deadline also covers DNS and slow reads.
    # Only the fixed transport receives the secret. Never put it on argv.
    client = await asyncio.create_subprocess_exec(
        sys.executable, "-IB", "-c",
        "import runpy,sys,json; f=runpy.run_path(sys.argv[1])['_post']; "
        "b,k,s=json.load(sys.stdin); sys.stdout.buffer.write(f(b.encode(),k,service=s))",
        str(Path(__file__).resolve()), env={"LANG": "C.UTF-8", "PATH": os.defpath},
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        data = json.dumps([body.decode(), key, service]).encode()
        output, _ = await client.communicate(data)
        if client.returncode:
            raise RuntimeError("live transport failure")
        return output
    finally:
        if client.returncode is None:
            try:
                client.kill()
            except ProcessLookupError:
                pass
            await asyncio.wait_for(client.wait(), 3)


def run(args):
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if (
        not args.allow_one_paid_request or args.authorized_commit != sha
        or args.max_estimated_micro_usd is None or not args.image_id or not args.ledger
        or os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS")
        or subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT)
    ):
        return {"status": "blocked", "reason": "requires_authorized_clean_local_run", "commit": sha}
    service = getattr(args, "provider", "openai")
    path = getattr(args, "key_file", None)
    # A file for one service must never be sent to another service.
    if (service not in ENDPOINTS or (path is None and service == "openai")
            or (path is not None and path.name != f"{service}.local.toml")):
        return {"status": "blocked", "reason": "provider_key_file_mismatch", "commit": sha}
    key = _read_key(path)
    if not key:
        return {"status": "blocked", "reason": "local_key_unavailable", "commit": sha}
    budget = ProposalBudget(max_estimated_micro_usd=args.max_estimated_micro_usd)
    runtime = DockerProposalRuntime(args.image_id)
    send = partial(_one_post, key=key, service=service)
    if service == "openai":
        provider, attempt = OpenAIProvider(send), propose_openai
    else:
        provider, attempt = Provider(send, live=True), propose
    harness = HarnessSpec("proposal-smoke", "Return one JSON object only.", model_route=provider.route)
    task_id = "live-proposal-" + sha
    with SQLiteEventStore(args.ledger) as store:
        tasks = TaskOrchestrator(store)
        if tasks.get_task(task_id):
            return {"status": "blocked", "reason": "existing_attempt", "commit": sha}
        tasks.create_task(task_id=task_id, user_id="smoke", goal="Fix addition", harness=harness)
        result = asyncio.run(attempt(
            store, context_for(task_id), harness=harness, runtime=runtime, provider=provider,
            budget=budget,
        ))
        return {**result.report, "commit": sha, "mode": "live", "edit_dispatches": 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-one-paid-request", action="store_true")
    parser.add_argument("--provider", choices=tuple(ENDPOINTS), default="openai",
                        help="Use --provider openai with --key-file /private/path/openai.local.toml")
    parser.add_argument("--key-file", type=Path,
                        help="Private <provider>.local.toml outside this checkout, containing only api_key")
    parser.add_argument("--authorized-commit")
    parser.add_argument("--image-id")
    parser.add_argument("--ledger", type=Path)
    parser.add_argument("--max-estimated-micro-usd", type=int)
    args = parser.parse_args()
    try:
        report = run(args)
    except Exception:
        report = {"status": "unknown", "reason": "configuration_or_transport"}
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "accepted" else 2


if __name__ == "__main__":
    raise SystemExit(main())
