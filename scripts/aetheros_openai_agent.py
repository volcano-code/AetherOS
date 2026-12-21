#!/usr/bin/env python3
"""OpenAI function-calling on public refund demos. Only 'live' can incur API charges."""

import argparse
import asyncio
from functools import partial
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.evaluation.agent_cases import DEMOS, RULE  # noqa: E402
from aetheros.integrations.hermes.proposal_runtime import DockerProposalRuntime  # noqa: E402
from aetheros.ledger import SQLiteEventStore  # noqa: E402
from aetheros.tasks.openai_agent import MAX_STEPS  # noqa: E402
from aetheros.tasks.openai_session import AgentProvider, DEFAULT_BUDGET, Session  # noqa: E402
from aetheros.tasks.proposal_store import CandidateStore  # noqa: E402
from aetheros.workbench.patch import patch_text  # noqa: E402
from scripts import aetheros_live_model_smoke as transport  # noqa: E402


def fixture(case):
    """Script the API only. The actual index, host verification and MCP peer must agree."""
    async def complete(body):
        request = json.loads(body)
        state = json.loads(request["messages"][-1]["content"])
        if "matches" not in state:
            name, args = "search", {}
        elif not state["evidence"]:
            ranks = [m["rank"] for m in state["matches"] if m["path"] == RULE]
            if ranks:
                name, args = "read", {"rank": ranks[0]}
            else:
                name, args = "stop", {"reason": "missing_evidence"}
        else:
            name = "propose"
            args = {"replacement": case.reference, "explanation": "Use merchant calendar days."}
        call = {"type": "function", "id": "call_fixture_" + name,
                "function": {"name": name, "arguments": json.dumps(args)}}
        return json.dumps({
            "model": request["model"],
            "choices": [{"finish_reason": "tool_calls", "message": {
                "role": "assistant", "content": None, "tool_calls": [call],
            }}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
        }).encode()
    return AgentProvider(complete, live=False)


def offline(args):
    from scripts.ci.openai_demo_review import review_offline

    runtime = DockerProposalRuntime(args.image_id)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        candidates = CandidateStore(root / "candidates")
        with SQLiteEventStore(root / "demo.sqlite") as store:
            rows = []
            for slug, case in DEMOS.items():
                session = Session(slug, store)
                result = asyncio.run(session.propose(runtime, fixture(case), candidates))
                report = result.report
                actions = [s.get("action") for s in report["agent_steps"]]
                if report["live_attempts"] or report["mode"] != "offline":
                    raise RuntimeError("unexpected live attempt")
                row = {"case": slug, "actions": actions, "proposal": report["status"],
                       "reason": report["reason"], "provider_attempts": report["provider_attempts"],
                       "live_attempts": 0, "edit_dispatches": 0, "test_dispatches": 0}
                if slug == "refund_missing":
                    if (actions != ["search", "stop"] or report["reason"] != "missing_evidence"
                            or report["status"] != "rejected" or result.candidate is not None):
                        raise RuntimeError("expected refusal")
                    row["status"] = "stopped"
                else:
                    if actions != ["search", "read", "propose"] or result.candidate is None:
                        raise RuntimeError("expected a verified candidate")
                    row.update(review_offline(
                        root, store, session.context(), case, session.harness, result.candidate,
                        test_image_id=args.test_image_id, hermes_python=args.hermes_python,
                    ))
                rows.append(row)
    return {"status": "passed", "mode": "offline", "model_responses": "scripted",
            "live_attempts": 0, "cases": rows}


def live(args):
    """One operator-approved run, no edits, tests, or retries, even after a crash."""
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if (not args.allow_paid_agent or args.authorized_commit != commit
            or args.max_requests != MAX_STEPS or args.case not in DEMOS
            or args.max_estimated_micro_usd != DEFAULT_BUDGET.max_estimated_micro_usd
            or os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS")
            or subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT)):
        return {"status": "blocked", "reason": "requires_authorized_clean_local_run"}
    if (not args.key_file or args.key_file.name != "openai.local.toml" or not args.state
            or args.state.resolve().is_relative_to(ROOT) or args.state.is_symlink()
            or args.state.exists()):
        return {"status": "blocked", "reason": "requires_private_key_and_new_state"}
    runtime = DockerProposalRuntime(args.image_id)
    key = transport._read_key(args.key_file)
    if not key:
        return {"status": "blocked", "reason": "local_key_unavailable"}
    # Atomic reservation for this state path precedes the ledger's per-task reservation.
    args.state.mkdir(mode=0o700)
    provider = AgentProvider(partial(transport._one_post, key=key, service="openai"), live=True,
                             cancelled=(args.state / "CANCEL").exists)
    with SQLiteEventStore(args.state / "ledger.sqlite") as store:
        session = Session(args.case, store)
        candidates = CandidateStore(args.state / "candidates")
        result = asyncio.run(session.propose(runtime, provider, candidates))
        if result.candidate is not None:
            # A private review copy, never an instruction to apply the patch.
            patch = patch_text(session.context().source, result.candidate.replacement)
            with (args.state / "unreviewed.patch").open("x", encoding="utf-8") as target:
                os.fchmod(target.fileno(), 0o600)
                target.write(patch)
        return {**result.report, "case": args.case, "commit": commit,
                "edit_dispatches": 0, "test_dispatches": 0,
                "review_required": result.candidate is not None}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("offline", allow_abbrev=False)
    demo.add_argument("--image-id", required=True)
    demo.add_argument("--test-image-id", required=True)
    demo.add_argument("--hermes-python", type=Path, required=True)
    paid = commands.add_parser("live", allow_abbrev=False, help="Billable. New private state only.")
    paid.add_argument("--image-id", required=True)
    paid.add_argument("--case", choices=tuple(DEMOS), required=True)
    paid.add_argument("--key-file", type=Path)
    paid.add_argument("--state", type=Path)
    paid.add_argument("--allow-paid-agent", action="store_true")
    paid.add_argument("--authorized-commit")
    paid.add_argument("--max-requests", type=int)
    paid.add_argument("--max-estimated-micro-usd", type=int)
    args = parser.parse_args(argv)
    try:
        report = offline(args) if args.command == "offline" else live(args)
    except Exception:
        report = {"status": "unknown", "reason": "configuration_or_execution"}
    print(json.dumps(report, indent=2))
    return 0 if report["status"] in {"passed", "accepted"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
