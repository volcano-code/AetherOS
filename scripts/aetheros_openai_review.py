#!/usr/bin/env python3
"""Review a stored public refund proposal locally. No API key or inference."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.evaluation.agent_cases import DEMOS  # noqa: E402
from aetheros.evaluation.oracle import _assess  # noqa: E402
from aetheros.ledger import SQLiteEventStore, canonical_json  # noqa: E402
from aetheros.tasks.openai_review import claim, recover, require, review_stream  # noqa: E402
from aetheros.tasks.openai_session import Session  # noqa: E402
from aetheros.testing.backend import DockerTestBackend  # noqa: E402
from scripts.ci.openai_demo_review import review_approved  # noqa: E402


def _verified_result(result, case, candidate, backend_digest):
    require(set(result) == {"status", "approval", "edit_dispatches", "test_dispatches",
                           "snapshot_digest", "cleanup_confirmed", "development_cases",
                           "independent_runs", "source_sha256", "backend_digest",
                           "development", "independent"})
    require(result["source_sha256"] == sha256(candidate.replacement.encode()).hexdigest()
            and result["backend_digest"] == backend_digest and result["cleanup_confirmed"] is True
            and result["approval"] == "operator_digest"
            and result["development_cases"] == len(case.development.outcomes)
            and all(type(result[k]) is int and result[k] == 1
                    for k in ("edit_dispatches", "test_dispatches", "independent_runs")))
    passed = True
    for suite in ("development", "independent"):
        reference = _assess(case, suite, None)
        row = result[suite]
        require(set(row) == {"status", "suite_sha256", "total", "matched"}
                and row["total"] == reference.total and row["suite_sha256"] == reference.suite_sha256
                and type(row["matched"]) is int and 0 <= row["matched"] <= reference.total)
        ok = row["matched"] == reference.total
        require(row["status"] == ("passed" if ok else "failed"))
        passed &= ok
    require(result["status"] == ("passed" if passed else "failed"))
    return json.loads(canonical_json(result))


def inspect(session, root):
    candidate, summary, _ = recover(session, root)
    events = session.store.verify_stream(review_stream(session.context().task_id))
    if not events:
        return {**summary, "status": "cancelled" if (root / "CANCEL").exists() else "pending_review"}
    decision = events[0]
    require(all(event.actor_id == session.owner and
                event.payload["candidate_digest"] == summary["candidate_digest"] for event in events))
    require(all(
        canonical_json(decision.payload[k]) == canonical_json(v) for k, v in summary.items()
    ))
    kinds = [event.event_type for event in events]
    if kinds == ["openai.review_denied"]:
        return {**summary, "status": "denied", "edit_dispatches": 0, "test_dispatches": 0}
    approved = ["openai.review_approved", "openai.review_started"]
    if kinds in (approved[:1], approved):
        return {**summary, "status": "incomplete", "replay_allowed": False}
    require(kinds == [*approved, "openai.review_settled"])
    result = _verified_result(events[-1].payload["result"], DEMOS[session.case_id],
                              candidate, decision.payload["backend_digest"])
    return {**summary, **result}


def run(args):
    root = args.state.absolute()
    require(root.resolve() == root and not root.is_relative_to(ROOT)
            and root.is_dir() and root.stat().st_uid == os.getuid()
            and not root.stat().st_mode & 0o077)
    for path in (root / "ledger.sqlite", root / "unreviewed.patch"):
        require(path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1)
    require((root / "candidates").is_dir() and not (root / "candidates").is_symlink())
    with SQLiteEventStore(root / "ledger.sqlite") as store:
        session = Session(args.case, store)
        if args.command == "deny":
            claim(session, root, args.candidate_digest, approve=False)
        elif args.command == "approve":
            require(args.hermes_python.is_file() and os.access(args.hermes_python, os.X_OK))
            backend = DockerTestBackend(args.test_image_id)
            candidate, decision = claim(session, root, args.candidate_digest, approve=True,
                                        backend_digest=backend.digest)
            result = review_approved(root, session, candidate, decision,
                                     test_image_id=backend.image_id, hermes_python=args.hermes_python)
            _, started = store.verify_stream(decision.stream_id)
            require(started.event_type == "openai.review_started")
            store.append(stream_id=decision.stream_id, event_type="openai.review_settled",
                         actor_id=session.owner, expected_previous_hash=started.event_hash,
                         payload={"candidate_digest": args.candidate_digest, "result": result})
        return inspect(session, root)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("inspect", "deny", "approve"):
        cmd = commands.add_parser(name, allow_abbrev=False)
        cmd.add_argument("--state", type=Path, required=True)
        cmd.add_argument("--case", choices=tuple(DEMOS), required=True)
        if name != "inspect":
            cmd.add_argument("--candidate-digest", required=True)
        if name == "approve":
            cmd.add_argument("--test-image-id", required=True)
            cmd.add_argument("--hermes-python", type=Path, required=True)
    try:
        report = run(parser.parse_args(argv))
    except Exception:
        report = {"status": "blocked", "reason": "unverified_or_consumed_review",
                  "replay_allowed": False}
    print(json.dumps(report, indent=2))
    return 0 if report["status"] in {"pending_review", "denied", "passed"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
