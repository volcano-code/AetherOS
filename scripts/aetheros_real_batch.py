#!/usr/bin/env python3
"""Run the ten public tasks once, serially. No oracle, remote provider or user repository."""

import argparse
import fcntl
import json
import re
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.approvals.cli import open_credentials  # noqa: E402
from aetheros.effects.gateway import content_digest  # noqa: E402
from aetheros.evaluation import TASKS  # noqa: E402
from aetheros.integrations.hermes.completion import ProposalBudget  # noqa: E402
from aetheros.integrations.hermes.local_qwen import profile  # noqa: E402
from aetheros.integrations.hermes.source import verify_hermes_checkout  # noqa: E402
from aetheros.ledger import GENESIS_HASH, canonical_json  # noqa: E402
from aetheros.testing.backend import DockerTestBackend  # noqa: E402
from aetheros.workbench.host import HERMES, Workbench, initialize  # noqa: E402
from aetheros.workbench.queue import TERMINAL, _issue  # noqa: E402
from aetheros.workbench.worker import LOCAL, Worker  # noqa: E402
from scripts.aetheros_eval_split import FROZEN_SHA, RUNTIME_SHA, check_public  # noqa: E402
from scripts.ci.github_fixture import GitHubFixture  # noqa: E402

OWNER = "batch:public"
STREAM = "evaluation:real:v1"
RULES = {
    "population": "all_ten_public_development_tasks", "denominator": 10,
    "max_rounds": 2, "repair": "confirmed_development_mismatch_only",
    "first": "first_round", "final": "last_attempt_no_best_of_selection",
    "independent": "after_all_frozen_all_examples_exact",
    "unavailable": "count_in_denominator_never_as_pass",
    "rescue": "failed_to_passed_over_independently_failed_first_with_repair_attempt",
    "regression": "passed_to_failed_on_valid_pairs",
    "miss": "development_pass_independent_fail",
    "approval": "automatic_fixture_per_action", "delivery": "local_git_fixture",
    "model_tools": False, "parallelism": 1, "human_edits": 0, "retry": False,
}


def require(condition):
    if not condition:
        raise ValueError("batch invariant failed")


def plan(commit, image, test_image):
    cases = [_issue(n) for n in range(13, 23)]
    require(len(cases) == len(TASKS) == 10 and {c["case_id"] for c in cases} == set(TASKS))
    return {
        "version": "aetheros.real.plan.v1", "commit": commit,
        "manifest_sha256": FROZEN_SHA, "runtime_sha256": RUNTIME_SHA,
        "hermes_image": image, "test_image": test_image,
        "backend_digest": DockerTestBackend(test_image).digest,
        "inference": profile(), "route": LOCAL.model_route, "harness_digest": LOCAL.digest,
        "system_prompt": LOCAL.system_prompt, "budget": ProposalBudget(wall_seconds=120).descriptor(),
        "rules": RULES,
        "slots": [{"issue": c["issue_number"], "case": c["case_id"],
                   "task_digest": content_digest(TASKS[c["case_id"]].manifest())} for c in cases],
    }


def save(path, value):
    with path.open("xb") as file:
        file.write((canonical_json(value) + "\n").encode())
        file.flush()
        os.fsync(file.fileno())


def approve(host, principal, job):
    """Only the dedicated synthetic host reaches this helper."""
    key = job["review_id"]
    view = host.inbox.get_review(principal, key)
    require(view["status"] == "pending" and view["owner_id"] == OWNER
            and view["kind"] == {"awaiting_edit": "workspace", "awaiting_test": "test",
                                 "awaiting_delivery": "github"}[job["status"]])
    receipt = host.inbox.record_decision(
        principal, key, decision="approved",
        **{k: view[k] for k in ("request_id", "action_digest", "review_digest")},
    )
    require(receipt["status"] == "approved")


def terminal_row(host, principal, job):
    candidates = {}
    for n, stage, _, key in job["reviews"]:
        if stage == "awaiting_edit":
            view = host.inbox.get_review(principal, key)
            require(view["status"] == "approved" and str(n) not in candidates)
            candidates[str(n)] = view["details"]["replacement"]
    return {"case": job["case_id"], "status": job["status"], "head": job["head"],
            "candidates": candidates}


def drive(host, worker, principal, identifier):
    for _ in range(32):
        job = host.queue.read(identifier)
        if job["status"] in TERMINAL:
            return job
        if job["status"].startswith("awaiting_"):
            view = host.inbox.get_review(principal, job["review_id"])
            if view["status"] == "pending":
                approve(host, principal, job)
            else:
                require(view["status"] == "approved")
        require(worker.step(identifier))
    raise ValueError("no terminal state")


def generate(args):
    check_public()
    verify_hermes_checkout(HERMES)
    root = args.output.resolve()
    require(not root.is_relative_to(ROOT))
    if args.resume:
        require((root / "state/ledger.sqlite").is_file() and not (root / "freeze.json").exists())
        saved = json.loads((root / "plan.json").read_bytes())
        commit = saved["commit"]
        require(re.fullmatch("[a-f0-9]{40}", commit))
        # The recovery driver and telemetry projections may evolve. Model,
        # task, worker, Git, grading and transport code must still match.
        subprocess.run(["git", "diff", "--quiet", commit, "--", "aetheros", "scripts/ci",
                        "evals/v1", ":(exclude)aetheros/workbench/trace.py",
                        ":(exclude)aetheros/workbench/telemetry.py",
                        ":(exclude)aetheros/evaluation/real_metrics.py",
                        ":(exclude)aetheros/approvals/static/*"], cwd=ROOT, check=True)
        policy = plan(commit, args.image_id, args.test_image_id)
        require(canonical_json(saved) == canonical_json(policy))
    else:
        require(not subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT))
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        policy = plan(commit, args.image_id, args.test_image_id)
        root.mkdir(mode=0o700)
    with (root / "batch.lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not args.resume:
            save(root / "plan.json", policy)
        run_registered(root, policy, args)


def run_registered(root, policy, args):
    state = root / "state"
    store, credentials = open_credentials(state)
    with store:
        if not args.resume:
            initialize(credentials, image_id=args.image_id, test_image_id=args.test_image_id,
                       hermes_python=args.hermes_python, local_model=True)
        host = Workbench(state, credentials)
        worker = Worker(host, GitHubFixture)
        require(host.local_model and not host.agent and worker.harness == LOCAL)
        require(host.config["image_id"] == policy["hermes_image"]
                and host.backend.digest == policy["backend_digest"]
                and host.config["hermes_python"] == str(args.hermes_python.expanduser().absolute()))
        if args.resume:
            registered, = store.verify_stream(STREAM)
            ids = registered.payload["jobs"]
            jobs = host.queue.list_jobs()
            require(registered.actor_id == OWNER and registered.event_type == "batch.planned"
                    and registered.payload["plan"] == content_digest(policy)
                    and ids == tuple(job["id"] for job in jobs))
            for slot, job in zip(policy["slots"], jobs, strict=True):
                require(job["owner_id"] == OWNER and job["case_id"] == slot["case"]
                        and job["issue_number"] == slot["issue"])
        grant = credentials.issue(OWNER)
        try:
            principal = credentials.authenticate(grant.token)
            if not args.resume:
                ids = [host.queue.submit(principal, {
                    "repository": "fixture/issue-export", "issue_number": slot["issue"],
                    "request_id": str(uuid4()),
                })["id"] for slot in policy["slots"]]
                registered = store.append(
                    stream_id=STREAM, actor_id=OWNER, event_type="batch.planned",
                    payload={"plan": content_digest(policy), "jobs": ids},
                    expected_previous_hash=GENESIS_HASH)
                print("planned", len(ids), content_digest(policy), flush=True)
            processed = 0
            frozen = []
            for slot, identifier in zip(policy["slots"], ids, strict=True):
                path = root / (slot["case"] + ".json")
                if args.resume and path.exists():
                    row = json.loads(path.read_bytes())
                    job = host.queue.read(identifier)
                    require(job["status"] in TERMINAL and row == terminal_row(host, principal, job))
                    frozen.append(content_digest(row))
                    continue
                if processed == args.limit:
                    print("paused", len(frozen), flush=True)
                    return
                job = drive(host, worker, principal, identifier)
                processed += 1
                row = terminal_row(host, principal, job)
                require(row["case"] == slot["case"])
                save(root / (slot["case"] + ".json"), row)
                frozen.append(content_digest(row))
                print(slot["issue"], job["case_id"], job["status"], job["reason"],
                      job["provider_attempts"], job["total_tokens"], flush=True)
            store.append(stream_id=STREAM, actor_id=OWNER, event_type="batch.frozen",
                         payload={"rows": frozen, "plan": content_digest(policy)},
                         expected_previous_hash=registered.event_hash)
            save(root / "freeze.json", {"rows": frozen, "plan": content_digest(policy)})
        finally:
            credentials.revoke(grant.credential_id)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image-id", required=True)
    parser.add_argument("--test-image-id", required=True)
    parser.add_argument("--hermes-python", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--resume", action="store_true", help="continue the same registered batch")
    parser.add_argument("--limit", type=int, choices=range(1, 11), default=10,
                        help="pause after this many newly settled tasks")
    args = parser.parse_args()
    try:
        generate(args)
    except Exception as exc:
        print("batch stopped", type(exc).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
