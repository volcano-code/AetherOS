"""Offline historical replay CLI. The workspace operator owns the local ledger."""

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aetheros.history.verify import verify
from aetheros.history.workflow import ACTIONS, Replay
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.ledger.models import canonical_json
from aetheros.ledger.store import SQLiteEventStore


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path)
    sub = parser.add_subparsers(dest="command", required=True)
    submit = sub.add_parser("submit")
    submit.add_argument("input", type=Path)
    submit.add_argument("--previous")
    sub.add_parser("status")
    step = sub.add_parser("decide")
    step.add_argument("action", choices=ACTIONS.values())
    step.add_argument("--repo", type=Path, required=True)
    step.add_argument("--output", type=Path)
    step.add_argument("--reviewer", choices=("operator", "assistant"), default="operator")
    decision = step.add_mutually_exclusive_group(required=True)
    decision.add_argument("--approve")
    decision.add_argument("--reject")
    check = sub.add_parser("verify")
    check.add_argument("--repo", type=Path, required=True)
    source = check.add_mutually_exclusive_group(required=True)
    source.add_argument("--report", type=Path)
    source.add_argument("--bundle", type=Path)
    args = parser.parse_args()
    if args.command == "verify":
        print(canonical_json(verify(args.repo, bundle=args.bundle, report_path=args.report)))
        return 0
    if not args.state:
        parser.error("--state is required for a replay")
    with SQLiteEventStore(args.state) as store:
        replay = Replay(store)
        if args.command == "submit":
            replay.submit(parse_protocol_json(args.input.read_bytes()), args.previous)
        elif args.command == "decide":
            replay.advance(args.action, args.approve or args.reject, args.repo, args.output,
                           reviewer=args.reviewer, reject=args.reject is not None)
        print(canonical_json(replay.status()))
        return int(replay.stage == "failed")


if __name__ == "__main__":
    raise SystemExit(main())
