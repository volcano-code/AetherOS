"""One reservation per slot. A disconnected run can continue but never retry a spent slot."""

import argparse
import asyncio
import fcntl
import json
import os
from pathlib import Path
import subprocess
from time import perf_counter_ns
from uuid import uuid4

from aetheros.integrations.hermes.proposal_runtime import DockerProposalRuntime
from aetheros.ledger.models import canonical_json
from aetheros.ledger.store import GENESIS_HASH, SQLiteEventStore
from .cases import ROOT
from .grade import require
from .protocol import BUDGET, HERMES, SYSTEM, completion, context, digest, parse, registered, save, slots

STREAM = "pairs:one-shot:v1"


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


async def attempt(case, slot, execution_id):
    start = perf_counter_ns()
    base, _ = context(case, slot["arm"])
    retrieved = perf_counter_ns() - start
    goal, broker = completion(base)
    require(digest(broker.body) == slot["request_sha256"], "unregistered prompt")
    request = dict(provider="custom", model=broker.model, goal=goal, system_prompt=SYSTEM,
                   execution_id=execution_id, user_id="proposal", max_iterations=1,
                   max_tokens=BUDGET.output_tokens)
    runtime = {}
    status = "runtime_error"
    candidate = None
    try:
        async with asyncio.timeout(BUDGET.wall_seconds - (perf_counter_ns() - start) / 1e9):
            await DockerProposalRuntime(HERMES).run(request, broker, runtime)
        if (broker.calls == 1 and broker.content and runtime.get("requests") == 1
                and runtime.get("termination_confirmed") and runtime.get("cleanup_confirmed")):
            try:
                source = parse(case.task, broker.content)
            except (TypeError, SyntaxError, ValueError, RecursionError):
                status = "invalid_candidate"
            else:
                candidate = digest(source.encode())
                status = "frozen"
    except TimeoutError:
        status = "timeout"
    except Exception:
        # Raw runtime errors can include machine details. Keep only bounded status codes.
        status = "runtime_error"
    return dict(status=status, response=broker.content, candidate_sha256=candidate,
                elapsed_ns=perf_counter_ns() - start, context_ns=retrieved,
                metrics=broker.metrics(), runtime=runtime)


def run(store, plan, commit):
    history = store.verify_stream(STREAM)
    head = history[-1].event_hash if history else GENESIS_HASH

    def emit(kind, data):
        nonlocal head
        event = store.append(stream_id=STREAM, actor_id="paired-host", event_type=kind,
                             payload=data, expected_previous_hash=head)
        head = event.event_hash

    registration = dict(plan_sha256=digest(plan), commit=commit, slots=16)
    if not history:
        emit("registered", registration)
    else:
        require(history[0].event_type == "registered" and history[0].payload == registration)
    for (case, _), slot in zip(slots(), plan["slots"], strict=True):
        n = slot["slot"]
        i = 2 * n - 1
        if len(history) > i:
            require(history[i].event_type == "reserved" and history[i].payload["slot"] == n)
            if len(history) > i + 1:
                require(history[i+1].event_type == "settled" and history[i+1].payload["slot"] == n)
                continue
            result = {"status": "interrupted"}
        else:
            execution_id = str(uuid4())
            emit("reserved", dict(slot=n, execution_id=execution_id, request_sha256=slot["request_sha256"]))
            result = asyncio.run(attempt(case, slot, execution_id))
        emit("settled", dict(slot=n, **result))
        print(n, case.task.slug, slot["arm"], result["status"], flush=True)
    events = store.verify_stream(STREAM)
    require(len(events) == 33)
    return json.loads(canonical_json([dict(e.hash_body(), event_hash=e.event_hash) for e in events]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--commit", required=True)
    args = parser.parse_args()
    require(git("rev-parse", "HEAD") == args.commit and not git("status", "--porcelain"),
            "requires clean registered checkout")
    plan = registered()
    args.state.mkdir(mode=0o700, exist_ok=True)
    with (args.state / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        frozen = args.state / "frozen.json"
        require(not frozen.exists(), "already frozen")
        with SQLiteEventStore(args.state / "slots.sqlite") as store:
            data = run(store, plan, args.commit)
        temporary = args.state / ("pending-" + uuid4().hex)
        save(temporary, data)
        os.replace(temporary, frozen)
        print("frozen", digest(data), flush=True)


if __name__ == "__main__":
    main()
