#!/usr/bin/env python3
"""Freeze verified single-completion traces, then grade outside the worker. Replay uses no Docker."""

import argparse
from copy import deepcopy
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.approvals.cli import open_credentials  # noqa: E402
from aetheros.effects.gateway import content_digest  # noqa: E402
from aetheros.evaluation import TASKS, grade, check_development  # noqa: E402
from aetheros.evaluation.real_metrics import summarize  # noqa: E402
from aetheros.integrations.hermes.workspace_client import parse_protocol_json  # noqa: E402
from aetheros.ledger import canonical_json  # noqa: E402
from aetheros.tasks.proposal_run import proposal_stream_id  # noqa: E402
from aetheros.testing.backend import DockerTestBackend, TestBackendResult  # noqa: E402
from aetheros.workbench import telemetry  # noqa: E402
from aetheros.workbench.host import Workbench  # noqa: E402
from aetheros.workbench.patch import digest, export  # noqa: E402
from aetheros.workbench.queue import TERMINAL  # noqa: E402
from aetheros.workbench.trace import project  # noqa: E402
from aetheros.workspaces.files import WorkspaceEdit  # noqa: E402
from scripts.aetheros_real_batch import OWNER, STREAM, check_public, plan, require, save  # noqa: E402

VERSION = "aetheros.real.results.v1"


def read(path):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 4 * 1024**2)
    return parse_protocol_json(path.read_bytes())


def validate_plan(policy):
    check_public()
    require(re.fullmatch("[0-9a-f]{40}", policy["commit"]))
    require(re.fullmatch("sha256:[0-9a-f]{64}", policy["hermes_image"]))
    expected = plan(policy["commit"], policy["hermes_image"], policy["test_image"])
    require(canonical_json(expected) == canonical_json(policy))


def candidate(task, source):
    edit = WorkspaceEdit(task.path, digest(task.before), source)
    return content_digest(edit.to_dict())


def observation(result):
    return {k: getattr(result, k) for k in
            ("status", "reason", "matched", "total", "suite_sha256", "duration_ms")}


def development(host, job, case, number, sha):
    refs = [ref for n, stage, ref, _ in job["reviews"] if n == number and stage == "awaiting_test"]
    if not refs:
        return None
    ref, = refs
    tests = host.services({**job, "round": number}).tests
    result = tests.read_result(ref)
    if not result.report:
        return None
    snapshot = tests.snapshots.load(ref)
    tests.snapshots.validate(snapshot)
    recorded = job["rounds"][number-1]
    require(snapshot.digest == recorded["snapshot_digest"] == result.report["snapshot_digest"]
            and recorded["evidence_digest"] == result.evidence_digest
            and {f.path: f.sha256 for f in snapshot.files}[case.path] == sha)
    observed = TestBackendResult.from_dict(result.report["result"])
    assessed = check_development(case, observed)
    require(observed.backend_digest == host.backend.digest
            and list(assessed.feedback_codes) == recorded["feedback_codes"])
    return observation(assessed)


def trial(host, policy, slot, job, row):
    case = TASKS[slot["case"]]
    require(job["owner_id"] == OWNER and job["case_id"] == row["case"] == case.slug
            and job["issue_number"] == slot["issue"] and job["head"] == row["head"]
            and job["status"] == row["status"] in TERMINAL)
    trace = project(host.store, job, local_model=True)
    parent = "repair:" + content_digest([OWNER, job["id"]])
    opened = [e.payload for e in host.store.verify_stream(parent) if e.event_type == "repair.opened"]
    for record, origin in zip(trace["rounds"], opened, strict=True):
        n = record["round"]
        proposal = record["proposal"]
        source = row["candidates"].get(str(n))
        run = host.store.verify_stream(proposal_stream_id(origin["task_id"]))
        if run:
            require(run[0].payload["image_id"] == policy["hermes_image"]
                    and run[0].payload["budget"] == policy["budget"]
                    and run[0].payload["harness_digest"] == policy["harness_digest"])
        if source is not None:
            require(proposal["status"] == "accepted"
                    and candidate(case, source) == proposal["candidate_digest"])
        sha = digest(source) if source is not None else None
        record.update(source_sha256=sha, development=development(host, job, case, n, sha))
    if job["status"] == "published":
        require(export(host, job)["source_sha256"] == trace["rounds"][-1]["source_sha256"])
    return {"case": case.slug, "issue": slot["issue"], "trace": trace, "reason": job["reason"]}


def frozen(root):
    """Validate every slot and all private candidate bytes before any oracle call."""
    policy, seal = read(root / "plan.json"), read(root / "freeze.json")
    validate_plan(policy)
    require(content_digest(policy) == seal["plan"])
    rows = [read(root / (slot["case"] + ".json")) for slot in policy["slots"]]
    require([content_digest(r) for r in rows] == seal["rows"])
    state = root / "state"
    require((state / "ledger.sqlite").is_file())
    store, credentials = open_credentials(state)
    with store:
        host = Workbench(state, credentials)
        start, end = store.verify_stream(STREAM)
        jobs = host.queue.list_jobs()
        require(host.local_model and not host.agent and start.actor_id == end.actor_id == OWNER
                and start.event_type == "batch.planned" and end.event_type == "batch.frozen"
                and canonical_json(end.payload) == canonical_json(seal)
                and start.payload["plan"] == seal["plan"]
                and start.payload["jobs"] == tuple(j["id"] for j in jobs)
                and host.backend.digest == policy["backend_digest"])
        trials = [trial(host, policy, slot, job, row)
                  for slot, job, row in zip(policy["slots"], jobs, rows, strict=True)]
        require(all(start.occurred_at <= job["updated_at"] <= end.occurred_at for job in jobs))
    sources = {r["case"]: r["candidates"] for r in rows}
    return {"version": VERSION, "plan": policy, "plan_sha256": seal["plan"],
            "sealed_ledger_head": end.event_hash, "trials": trials,
            "sources_sha256": content_digest(sources)}, sources


def score(root, output):
    data, sources = frozen(root)
    validate_trials(data, sources, graded=False)
    output.mkdir(mode=0o700)
    save(output / "candidates.json", sources)
    save(output / "frozen.json", data)
    data["freeze_sha256"] = content_digest(data)
    backend = DockerTestBackend(data["plan"]["test_image"])
    for item in data["trials"]:
        case = TASKS[item["case"]]
        for row in item["trace"]["rounds"]:
            result = None
            if row["source_sha256"] is not None:
                source = sources[case.slug][str(row["round"])]
                require(digest(source) == row["source_sha256"])
                observed = grade(case, source, backend, suite="independent")
                require(observed.source_sha256 == row["source_sha256"]
                        and observed.backend_digest == backend.digest and not observed.feedback_codes)
                result = observation(observed)
            row["independent"] = result
    data["summary"] = summarize(data["trials"])
    data["results_sha256"] = content_digest(data)
    replay(data, sources)
    save(output / "report.json", data)
    return data["summary"]


def check_grade(case, score, *, independent):
    manifest = case.manifest()
    require(score["suite_sha256"] == manifest["oracle_sha256" if independent else "dev_sha256"])
    examples = case.independent if independent else case.development
    size = len(examples.outcomes)
    require(telemetry.count(score["total"]) == size)
    if score["duration_ms"] is not None:
        telemetry.count(score["duration_ms"])
    if score["status"] in ("passed", "failed"):
        require(telemetry.count(score["matched"]) <= size)
        passed = score["status"] == "passed"
        require(passed == (score["matched"] == size)
                and score["reason"] == ("all_matched" if passed else "assertion_mismatch"))
    else:
        require(score["status"] in ("invalid", "blocked") and score["matched"] is None)


def validate_trials(data, sources, *, graded):
    policy = data["plan"]
    validate_plan(policy)
    require(data["version"] == VERSION and data["plan_sha256"] == content_digest(policy)
            and set(sources) == set(TASKS) and data["sources_sha256"] == content_digest(sources))
    identities = set()

    def unique(key):
        require(re.fullmatch("[0-9a-f]{20}", key) and key not in identities)
        identities.add(key)

    for slot, item in zip(policy["slots"], data["trials"], strict=True):
        case = TASKS[slot["case"]]
        trace = item["trace"]
        unique(trace["trace"])
        require(slot["case"] == item["case"] and slot["issue"] == item["issue"]
                and trace["mode"] == "local_qwen" and trace["version"] == 2
                and trace["status"] in TERMINAL and trace["billed_cost"] is None)
        rows = trace["rounds"]
        require(len(rows) <= 2)
        for name in ("elapsed_ms", "queue_ms", "active_ms"):
            if trace[name] is not None:
                telemetry.count(trace[name])
        if all(trace[k] is not None for k in ("elapsed_ms", "queue_ms", "active_ms")):
            require(abs(trace["elapsed_ms"] - trace["queue_ms"] - trace["active_ms"]) <= 1)
        if len(rows) == 2:
            require(rows[0]["development"]["status"] == "failed" and rows[0]["outcome"] == "repairable")
        accepted = set()
        for n, row in enumerate(rows, 1):
            unique(row["task"])
            require(row["round"] == n)
            proposal = row["proposal"]
            if proposal:
                unique(proposal["execution"])
                require((proposal["calls"] is None) == (proposal["status"] == "unconfirmed"))
                require(proposal["model"] == policy["inference"]["model"]
                        and proposal["budget"] == policy["budget"]
                        and proposal["status"] in ("accepted", "unknown", "rejected", "unconfirmed"))
                if proposal["calls"] is not None:
                    require(len(proposal["calls"]) <= 1)
                    for call in proposal["calls"]:
                        unique(call["call"])
                        require(call["tool"] is None and call["action"] is None and call["ordinal"] == 1
                                and call["call"] == content_digest([proposal["execution"], 1])[:20]
                                and 0 < call["request_bytes"] <= policy["budget"]["request_bytes"]
                                and re.fullmatch("[0-9a-f]{64}", call["request_sha256"]))
                        if call["usage"] is not None:
                            telemetry.usage_of([call])
                            require(call["usage"]["completion_tokens"] <= policy["budget"]["output_tokens"])
                        for value in [call["chat_ns"], *call["timings_ns"].values()]:
                            if value is not None:
                                telemetry.count(value)
            source = sources[case.slug].get(str(n))
            if source is not None:
                accepted.add(str(n))
                require(proposal["status"] == "accepted" and proposal["calls"]
                        and proposal["calls"][0]["usage"] and proposal["calls"][0]["response_sha256"]
                        and proposal["candidate_digest"] == candidate(case, source)
                        and row["source_sha256"] == digest(source) and source != case.before)
            else:
                require(not row["actions"] and row["source_sha256"] is None and row["development"] is None
                        and (not proposal or proposal["status"] != "accepted"))
            actions = row["actions"]
            order = ["edit", "test", "delivery"]
            require([a["kind"] for a in actions] == order[:len(actions)])
            for action in actions:
                unique(action["receipt"])
                unique(action["effect"])
                require(action["decision"] == "approved")
            if row["development"] is not None:
                require(re.fullmatch("[a-f0-9]{64}", row["test_evidence_digest"]))
                require(len(actions) >= 2 and actions[1]["dispatched"])
                check_grade(case, row["development"], independent=False)
            if len(actions) == 3:
                require(n == len(rows) and row["development"]["status"] == "passed")
            if graded:
                require((source is None) == (row["independent"] is None))
                if source is not None:
                    check_grade(case, row["independent"], independent=True)
            else:
                require("independent" not in row)
        require(accepted == set(sources[case.slug]))
        actions = [a for row in rows for a in row["actions"]]
        if trace["status"] == "published":
            require(len(rows[-1]["actions"]) == 3 and actions[-1]["effect_status"] == "succeeded")
        metrics = telemetry.totals(rows)
        require(canonical_json(trace["totals"]) == canonical_json(metrics)
                and trace["total_tokens"] == (metrics["usage"] or {}).get("total_tokens")
                and trace["receipts"] == len(actions) and trace["dispatches"] == sum(a["dispatched"] for a in actions))


def replay(report, sources):
    data = deepcopy(report)
    checksum = data.pop("results_sha256")
    require(checksum == content_digest(data))
    validate_trials(data, sources, graded=True)
    summary = data.pop("summary")
    require(canonical_json(summary) == canonical_json(summarize(data["trials"])))
    for item in data["trials"]:
        for row in item["trace"]["rounds"]:
            row.pop("independent")
    freeze = data.pop("freeze_sha256")
    require(freeze == content_digest(data))
    return summary


def regrade(report, sources, test_image):
    """Explicit operator-selected Docker image. No generation or repair on this path."""
    replay(report, sources)
    require(test_image == report["plan"]["test_image"])
    backend = DockerTestBackend(test_image)
    checks = 0
    for item in report["trials"]:
        case = TASKS[item["case"]]
        for row in item["trace"]["rounds"]:
            if row["source_sha256"] is None:
                continue
            source = sources[case.slug][str(row["round"])]
            for suite in ("development", "independent"):
                expected = row[suite]
                if expected is None:
                    continue
                observed = grade(case, source, backend, suite=suite)
                require(observed.source_sha256 == row["source_sha256"]
                        and observed.backend_digest == backend.digest
                        and all(getattr(observed, k) == expected[k] for k in
                                ("matched", "status", "reason", "total", "suite_sha256")))
                checks += 1
    return {"verified_grades": checks, "model_calls": 0, "report": report["results_sha256"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("score")
    run.add_argument("--run", type=Path, required=True)
    run.add_argument("--output", type=Path, required=True)
    check = commands.add_parser("replay")
    check.add_argument("--input", type=Path, required=True)
    verify = commands.add_parser("regrade", help="execute frozen candidates in Docker")
    verify.add_argument("--input", type=Path, required=True)
    verify.add_argument("--test-image-id", required=True)
    args = parser.parse_args()
    try:
        if args.command == "score":
            result = score(args.run, args.output)
        else:
            report = read(args.input / "report.json")
            sources = read(args.input / "candidates.json")
            if args.command == "replay":
                result = replay(report, sources)
            else:
                result = regrade(report, sources, args.test_image_id)
    except Exception as exc:
        print("check failed", type(exc).__name__, file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
