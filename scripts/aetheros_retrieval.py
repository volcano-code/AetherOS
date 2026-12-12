#!/usr/bin/env python3
"""Run a public direct baseline, paired offline Hermes comparison, or local replay."""

import argparse
import json
from pathlib import Path
import re
import signal
import subprocess
import sys
from threading import Event
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.effects.gateway import content_digest  # noqa: E402
from aetheros.integrations.hermes.source import EXPECTED_HERMES_SHA  # noqa: E402
from aetheros.integrations.hermes.workspace_client import parse_protocol_json  # noqa: E402
from aetheros.ledger import SQLiteEventStore, canonical_json  # noqa: E402
from aetheros.retrieval.benchmark import CORPUS_SHA256, K, STRATEGIES, evaluate, load_cases  # noqa: E402
from aetheros.retrieval.host import ReadSession  # noqa: E402
from aetheros.retrieval.index import Index  # noqa: E402
from aetheros.retrieval.protocol import PROTOCOL, SERVER_INFO, TOOLS, invoke  # noqa: E402
from aetheros.security.approval import ApprovalRequest, decide  # noqa: E402
from scripts.ci.build_retrieval import RECORDS, source_digest  # noqa: E402
from scripts.ci.retrieval_transport import connect  # noqa: E402


def _require(condition):
    if not condition:
        raise ValueError("inconsistent retrieval evidence")


def baseline():
    cases = load_cases()
    indices = {c["id"]: Index(c["files"], c["target"]) for c in cases}
    return evaluate(cases, lambda key, strategy, query, k: indices[key].search(query, strategy, k))


def _identity(commit, image):
    _require(re.fullmatch("[0-9a-f]{40}", commit) and re.fullmatch("sha256:[0-9a-f]{64}", image))
    return {
        "version": 1, "mode": "offline_hermes_stdio", "commit": commit, "image_id": image,
        "corpus": CORPUS_SHA256, "hermes": EXPECTED_HERMES_SHA, "probe": source_digest(),
        "protocol": PROTOCOL, "manifest": content_digest([SERVER_INFO, TOOLS]),
        "dependencies": sorted(RECORDS), "approval": "synthetic_host_per_call",
        "live_model": False, "tokens": None, "billed_cost": None,
    }


def _latency(samples):
    values = sorted(samples)
    _require(values and all(type(t) is int and 0 < t < 2**63 for t in values))
    # Nearest-rank quantiles. Retain nanosecond samples for independent recomputation.
    return {f"p{q}": values[(len(values) * q - 1) // 100] / 1000 for q in (50, 95)}


def _timing(logs, starts):
    return {"calls": len(logs), "matched": len(logs),
            "searches": sum(r["tool"] == "search" for r in logs),
            "reads": sum(r["tool"] == "read" for r in logs),
            "direct_us": _latency(r["direct_ns"] for r in logs),
            "mcp_us": _latency(r["mcp_ns"] for r in logs),
            "startup_us": _latency(starts)}


def _exercise(index, query, call):
    """Use the same query for every method and re-read every ranked citation."""
    result = {}
    for strategy in STRATEGIES:
        if strategy == "fixed":
            continue
        args = dict(query=query, revision=index.revision, strategy=strategy, k=K)
        hits = call(strategy, "search", args)["citations"]
        result[strategy] = hits
        for hit in hits:
            ref = {k: hit[k] for k in ("revision", "path", "start", "end")}
            _require(call(strategy, "read", ref)["citations"] == [hit])
    return result


def _row(key, strategy, name, args, result):
    return {"case_id": key, "strategy": strategy, "tool": name,
            "arguments_sha256": content_digest(args), "result_sha256": content_digest(result)}


def _approved_call(store, session, key, records):
    def approved(strategy, name, args):
        action = session.prepare(name, args)
        owner = "retrieval-fixture"
        approval = decide(ApprovalRequest("fixture-" + action.effect_id, owner, action.action_digest),
                          actor_id=owner, action_digest=action.action_digest, approve=True)
        result = session.dispatch(action, approval)
        events = store.verify_stream(action.stream_id)
        _require([e.event_type for e in events] == [
            "effect.intent_recorded", "effect.permit_issued", "effect.dispatch_started",
            "effect.settled",
        ] and events[-1].payload["outcome"] == "succeeded"
            and events[-1].payload["result_digest"] == "sha256:" + content_digest(result))
        direct, mcp = session.measurements[-1]
        records.append({**_row(key, strategy, name, args, result), "direct_ns": direct,
                        "mcp_ns": mcp, "action_digest": action.action_digest,
                        "ledger_head": events[-1].event_hash})
        return result
    return approved


def compare(store, image_id, commit, connector=connect, cancel=None):
    cancel = cancel or Event()
    report = _identity(commit, image_id)
    cases = load_cases()
    starts, records, rankings = [], [], {}
    for case in cases:
        key, target = case["id"], case["target"]
        index = Index(case["files"], target)
        start = perf_counter_ns()
        with connector(image_id, case["files"], target, index.revision, cancel) as peer:
            starts.append(perf_counter_ns() - start)
            session = ReadSession(store, "retrieval-fixture", key, index, peer, target, case["issue"])
            rankings[key] = _exercise(index, case["issue"], _approved_call(store, session, key, records))
    # Only after all peers have exited do we grade against the host-only annotations.
    metrics = evaluate(cases, lambda key, strategy, *_: rankings[key][strategy])
    report.update(records=records, startup_ns=starts, metrics=metrics, transport=_timing(records, starts))
    report["sha256"] = content_digest(report)
    replay(report)
    return report


def replay(report):
    """Recompute plan, results, scoring and quantiles. No dispatch or model calls."""
    _require(type(report) is dict)
    core = {k: v for k, v in report.items() if k != "sha256"}
    _require(content_digest(core) == report.get("sha256"))
    identity = _identity(core["commit"], core["image_id"])
    _require(set(core) == set(identity) | {"startup_ns", "records", "metrics", "transport"})
    _require(canonical_json(identity) == canonical_json({k: core[k] for k in identity}))
    logs, starts = core["records"], core["startup_ns"]
    cases = load_cases()
    _require(type(logs) is list and type(starts) is list and len(starts) == len(cases))
    expected = []
    for case in cases:
        index = Index(case["files"], case["target"])

        def direct(strategy, name, args):
            value = invoke(index, name, args)
            expected.append(_row(case["id"], strategy, name, args, value))
            return value

        _exercise(index, case["issue"], direct)
    _require(len(logs) == len(expected))
    for obs, want in zip(logs, expected, strict=True):
        _require(set(obs) == set(want) | {"direct_ns", "mcp_ns", "action_digest", "ledger_head"}
                 and all(obs[k] == v for k, v in want.items())
                 and re.fullmatch("sha256:[a-f0-9]{64}", obs["action_digest"])
                 and re.fullmatch("[a-f0-9]{64}", obs["ledger_head"]))
    for key in ("action_digest", "ledger_head"):
        _require(len({r[key] for r in logs}) == len(logs))
    _require(canonical_json(baseline()) == canonical_json(core["metrics"]))
    timing = _timing(logs, starts)
    _require(canonical_json(timing) == canonical_json(core["transport"]))
    return timing


def _commit():
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()
    _require(not git("status", "--porcelain", "--ignore-submodules=none")
             and git("rev-parse", "HEAD:vendor/hermes") == EXPECTED_HERMES_SHA)
    return git("rev-parse", "HEAD")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("baseline")
    run = sub.add_parser("compare")
    run.add_argument("--image-id", required=True)
    run.add_argument("--run-dir", type=Path, required=True)
    sub.add_parser("replay").add_argument("--input", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "baseline":
            value = baseline()
        elif args.command == "replay":
            with args.input.open("rb") as file:
                data = file.read(512 * 1024 + 1)
            _require(len(data) <= 512 * 1024)
            value = replay(parse_protocol_json(data))
        else:
            cancel = Event()
            signal.signal(signal.SIGTERM, lambda *_: cancel.set())
            commit = _commit()
            root = args.run_dir.resolve()
            _require(not root.is_relative_to(ROOT))
            root.mkdir(mode=0o700)
            with SQLiteEventStore(root / "ledger.sqlite") as store:
                report = compare(store, args.image_id, commit, cancel=cancel)
            _require(not cancel.is_set() and commit == _commit())
            with (root / "report.json").open("x", encoding="utf-8") as f:
                json.dump(report, f, ensure_ascii=False, indent=2, allow_nan=False)
                f.write("\n")
            value = report["transport"]
        print(json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False))
        return 0
    except (Exception, KeyboardInterrupt) as error:
        # Tool data, command lines and private state do not belong in public diagnostics.
        print("retrieval check failed", type(error).__name__, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
