#!/usr/bin/env python3
"""Offline project localization and expression repair with explicit public evidence."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.history import eighteen, twentyone as study, twentyone_review as review  # noqa: E402
from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.history.admit_runner import fingerprint  # noqa: E402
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


def experiment(args):
    action = args.command
    if action in ("check-product", "check-sources"):
        from aetheros.history import twentyone_product as product

        native = study.load(args.directory / "native.json")
        if action == "check-sources":
            return product.check_sources(
                native, args.upstream, args.humanize_bundle, args.dotenv_bundle
            )
        return dict(
            native=product.check_native(native),
            workbench=product.check_browser(study.load(args.directory / "workbench.json"), native),
        )
    if action == "freeze":
        plan = study.register()
        args.directory.mkdir()
        save_new(args.directory / "plan.json", plan)
        return dict(plan=fingerprint(plan))
    roots = {p.name.removesuffix(".git"): p for p in getattr(args, "roots", [])}
    if action == "prepare":
        return study.prepare(roots, args.vector_cache)
    path = args.directory
    plan = study.load(path / "plan.json")
    if action == "time-reference":
        result = study.time_reference(roots, plan)
        save_new(path / "reference.json", result)
        return study.check_reference(plan, result)
    if action == "run":
        require(not (path / "frozen.json").exists(), "already sealed")
        result = study.run(roots, plan, args.vector_cache, args.ledger)
        save_new(path / "frozen.json", study.load(args.ledger / "frozen.json"))
        return result
    frozen = study.load(path / "frozen.json")
    if action == "score":
        labels = review.targets(roots, plan, frozen)
        result = review.recount(plan, frozen, labels)
        save_new(path / "report.json", result)
        return review.check(plan, frozen, result)
    if action == "check":
        result = review.check(plan, frozen, study.load(path / "report.json"))
        if (path / "reference.json").is_file():
            result["reference"] = study.check_reference(plan, study.load(path / "reference.json"))
        return result
    return study.replay(roots, plan, frozen, getattr(args, "vector_cache", None))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for action in ("locate", "evaluate"):
        cmd = commands.add_parser(action)
        cmd.add_argument("repository")
        cmd.add_argument("--ticket", type=Path, required=True)
        cmd.add_argument("--output", type=Path, required=True)
        cmd.add_argument("--vector-cache", type=Path)
    for name in (
        "freeze",
        "prepare",
        "run",
        "score",
        "check",
        "replay",
        "verify",
        "time-reference",
        "check-product",
        "check-sources",
    ):
        cmd = commands.add_parser(name)
        if name != "prepare":
            cmd.add_argument(
                "--directory",
                type=Path,
                default=study.EV,
                required=name in ("freeze", "run", "score", "time-reference"),
            )
        if name == "check-sources":
            cmd.add_argument("--upstream", type=Path, required=True)
            cmd.add_argument("--humanize-bundle", type=Path, required=True)
            cmd.add_argument("--dotenv-bundle", type=Path, required=True)
        if name not in ("freeze", "check", "check-product", "check-sources"):
            cmd.add_argument(
                "--roots",
                nargs=4,
                type=Path,
                required=True,
                help="local parent repositories, named like the development set",
            )
        if name in ("prepare", "run", "verify"):
            cmd.add_argument("--vector-cache", type=Path, required=True)
        if name == "run":
            cmd.add_argument("--ledger", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command not in ("locate", "evaluate"):
        return experiment(args)
    return evaluate(
        Repository.open(args.repository),
        args.ticket,
        args.output,
        vectors=VectorIndex(path=args.vector_cache),
        only_locate=args.command == "locate",
    )


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False))
