#!/usr/bin/env python3
"""Offline project localization and expression repair with explicit public evidence."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.history import eighteen  # noqa: E402
from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.integrations.hermes.workspace_client import parse_protocol_json  # noqa: E402
from aetheros.workbench import auto_jobs, resolution  # noqa: E402
from aetheros.workbench.local_repository import Repository  # noqa: E402
from aetheros.workbench.vector_index import VectorIndex  # noqa: E402


def evaluate(repo, ticket_file, output, *, vectors, only_locate=False):
    """Single-operator CLI. It cannot supply adapters, references or approved tests."""
    require(not output.exists(), "choose a new output file")
    require(ticket_file.stat().st_size <= 16384, "public ticket too large")
    data = parse_protocol_json(ticket_file.read_bytes())
    require(type(data) is dict and set(data) == {"issue", "examples"}, "public ticket required")
    issue = auto_jobs.issue_text(data["issue"])
    ticket = auto_jobs.ticket(issue, json.dumps(data["examples"], allow_nan=False))
    result = dict(scope="public_only", revision=repo.revision, policy=resolution.VERSION)
    if only_locate:
        point = resolution.locate(repo, ticket, vectors)
    else:
        point, audit, _ = asyncio.run(
            resolution.generate(repo, ticket, eighteen.MODEL, vectors=vectors)
        )
        result.update(decision=audit["decision"], events=audit["events"], model=eighteen.MODEL.pin)
    result["resolution"] = resolution.summary(point)
    save_new(output, result)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for action in ("locate", "evaluate"):
        cmd = commands.add_parser(action)
        cmd.add_argument("repository")
        cmd.add_argument("--ticket", type=Path, required=True)
        cmd.add_argument("--output", type=Path, required=True)
        cmd.add_argument("--vector-cache", type=Path)
    args = parser.parse_args(argv)
    return evaluate(
        Repository.open(args.repository),
        args.ticket,
        args.output,
        vectors=VectorIndex(path=args.vector_cache),
        only_locate=args.command == "locate",
    )


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False))
