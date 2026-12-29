#!/usr/bin/env python3
"""Preview a public-only expression repair on one local commit. Never apply it."""

import argparse
import asyncio
import json
from pathlib import Path
import re
from subprocess import SubprocessError
import sys
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import causal_score, reliable_study as prior  # noqa: E402
from aetheros.history.admission import require  # noqa: E402
from aetheros.history.admit_runner import fingerprint  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402
from aetheros.history.snapshot import digest  # noqa: E402
from aetheros.workbench import (  # noqa: E402
    auto_jobs,
    causal_boundaries,
    causal_context,
    causal_search,
    causal_iterator,
    delivery_bundle,
    execution_context,
    grounded_revision,
)
from aetheros.workbench.local_repository import Repository  # noqa: E402

FORMAT = "local-public-preview.v1"
MODEL = prior.MODEL


def parse(data):
    require(type(data) is dict and set(data) == {"issue", "examples"}, "unexpected ticket")
    examples = data["examples"]
    issue = auto_jobs.issue_text(data["issue"])
    if isinstance(examples, list) and any(
        isinstance(row, dict) and "take" in row for row in examples
    ):
        t = causal_iterator.parse(issue, examples)
    else:
        t = auto_jobs.ticket(issue, json.dumps(examples))
    require(
        t.inputs and t.actual and fingerprint(t.expected) != fingerprint(t.actual),
        "need a failing example with parent observations",
    )
    return t


async def _draft(solve, mode, recorded):
    if mode == "rules":

        async def forbidden(_):
            raise ValueError("model request in rules mode")

        return await solve(forbidden), None

    client = prior.long_agent.transport(MODEL)
    if recorded is None:
        client._mounts(MODEL.arm)
        async with client.session(MODEL.arm) as (complete, session):
            require(session["version"] == prior.VERSION, "unexpected runtime")
            result = await solve(prior.autopilot.requester(client, MODEL.arm, complete))
    else:
        session = recorded["session"]
        turns = iter(row["turn"] for row in recorded["attempts"] if row["turn"] is not None)

        async def replay(prompt):
            t = next(turns, None)
            require(t is not None, "missing inference receipt")
            return (*client.verify(prompt, t, MODEL.arm), t)

        result = await solve(replay)
        require(next(turns, None) is None, "unused inference receipt")
    require(
        session["version"] == prior.VERSION
        and session["arm"] == MODEL.arm
        and session["exited"] is True
        and session["removed"] is True
        and causal_score._sha(session["session_sha256"]),
        "invalid local session",
    )
    for row in result[0]:
        if row["turn"] is not None:
            causal_score._receipt(row["turn"])
    return result, session


async def preview(repo, ticket, binding, *, recorded=None, execute=False):
    """Use the constant slice for both location and editing. Replay each public call in order."""
    live = recorded is None
    trace = execution_context.spectrum if live or execute else None
    probe = prior.Witness(trace, None if live else recorded["search_calls"])

    def locate(program, driver, inputs):
        return causal_context.resolve(repo, program).trace(program, driver, inputs, run=probe)

    point, encoder = prior.locate(
        repo,
        ticket,
        prior.vector_index.VectorIndex() if live else None,
        locate,
        None if live else recorded["encoder"],
    )
    keys, _ = prior.vector_index.documents(repo, encoder["profile"])
    same(encoder["documents"], fingerprint(keys))
    result = dict(
        binding=binding,
        encoder=encoder,
        location=point,
        search_calls=probe.close(),
        status="not_reproduced",
        context=None,
        attempts=[],
        calls=[],
        session=None,
        patch=None,
    )
    diff, modules = "", {}
    if point["choice"] is not None:
        hit = point["probes"][point["choice"]]
        require(hit["matched"] is True, "unconfirmed location")
        same([o["value"] for o in hit["observations"]], ticket.actual)
        scope = causal_context.resolve(repo, execution_context.bundle(repo, hit, {}))
        tests = prior.Witness(trace, None if live else recorded["calls"])

        def check(program, driver, inputs):
            return scope.trace(program, driver, inputs, run=tests)

        async def solve(ask):
            return await causal_search.solve(
                repo,
                grounded_revision.ground(ticket, hit),
                hit,
                ask,
                trace=check,
                mode=binding["mode"],
            )

        (rows, proposal), session = await _draft(solve, binding["mode"], recorded)
        result.update(
            attempts=rows,
            session=session,
            calls=None,
            context=scope.receipt(),
            status="no_patch" if rows else "no_candidate",
        )
        if proposal:
            code, modules, diff = causal_boundaries.render(repo, hit["sites"], proposal["edits"])
            require(
                diff
                and rows[-1]["status"] == "public_pass"
                and rows[-1]["executed"]
                and rows[-1]["patch"] == fingerprint(diff)
                and diff == proposal["diff"]
                and code == proposal["code"]
                and modules == proposal["modules"],
                "patch differs from tested candidate",
            )
            result.update(status="review", patch=digest(diff.encode()))
        elif ticket.adapter == causal_iterator.PREFIX:
            extra, pair = causal_iterator.recover(repo, ticket, hit, rows, check)
            if extra:
                rows.append(extra)
            if pair:
                modules, diff = pair["modules"], pair["diff"]
                result.update(status="review", patch=digest(diff.encode()))
        result["calls"] = tests.close()
    if not live:
        same(result, recorded)
    return result, diff.encode(), modules


def arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="op", required=True)
    propose = commands.add_parser("propose", help="run local BGE and isolated public probes")
    verify = commands.add_parser(
        "verify", help="rebuild and compare the proposal without inference"
    )
    for p in (propose, verify):
        p.add_argument("--source", required=True, metavar="GIT_DIR::FULL_SHA")
        p.add_argument("--ticket", required=True, type=Path, metavar="PUBLIC_JSON")
        p.add_argument("--output", required=True, type=Path, metavar="PREVIEW_DIR")
    propose.add_argument(
        "--rules-only", action="store_true", help="skip Qwen and use local search rules"
    )
    verify.add_argument(
        "--digest", required=True, help="independently retained digest printed by propose"
    )
    verify.add_argument(
        "--execute", action="store_true", help="also repeat the isolated Python executions"
    )
    return parser.parse_args(argv)


def run(argv=None):
    args = arguments(argv)
    path, sep, pin = args.source.rpartition("::")
    require(path and sep and re.fullmatch("[a-f0-9]{40}", pin), "pin the complete commit ID")
    root = Path(path).expanduser().resolve(strict=True)
    out = args.output
    require(
        not out.is_symlink() and not out.resolve().is_relative_to(root),
        "keep previews outside the source",
    )
    patch = out / "proposal.patch"
    evidence = out / "evidence.json"
    data = delivery_bundle.load(args.ticket)
    ticket = parse(data)
    repo = Repository.open(args.source)
    require(repo.revision == pin, "commit changed")
    live = args.op == "propose"
    if live:
        mode = "rules" if args.rules_only else "adaptive"
        recorded = None
        out.mkdir(mode=0o700)
    else:
        recorded = delivery_bundle.load(evidence)
        require(args.digest == fingerprint(recorded), "preview digest mismatch")
        mode = recorded["binding"]["mode"]
        require(mode in ("adaptive", "rules"), "unknown mode")
    binding = dict(
        format=FORMAT,
        search=causal_search.VERSION,
        context=causal_context.VERSION,
        repo=repo.key,
        revision=pin,
        ticket=fingerprint(data),
        mode=mode,
        model=MODEL.pin if mode == "adaptive" else None,
    )
    if ticket.adapter == causal_iterator.PREFIX:
        binding["iterator"] = causal_iterator.VERSION
    if not live:
        same(binding, recorded["binding"])
    result, diff, _ = asyncio.run(
        preview(repo, ticket, binding, recorded=recorded, execute=not live and args.execute)
    )
    if live:
        prior.write(evidence, result)
        same(result, delivery_bundle.load(evidence))
        if diff:
            with patch.open("xb") as f:
                f.write(diff)
    require(
        not patch.is_symlink()
        and (
            patch.is_file() and patch.stat().st_size == len(diff) and patch.read_bytes() == diff
            if diff
            else not patch.exists()
        ),
        "patch mismatch",
    )
    rows = result["attempts"]
    turns = [r["turn"] for r in rows if r["turn"] is not None]
    return dict(
        status=result["status"],
        mode=mode,
        digest=fingerprint(result),
        revision=pin,
        origin=rows[-1]["origin"] if diff else None,
        attempts=len(rows),
        probes=len(result["search_calls"]),
        executions=len(result["calls"]),
        requests=len(turns),
        tokens=sum(t["usage"]["total_tokens"] for t in turns),
        public_examples=len(ticket.inputs),
        patch=result["patch"],
        linked=any(r["stage"] == "linked" for r in rows),
        elapsed_ms=sum(t["elapsed_ms"] for t in turns),
        errors=[r["error"] for r in rows if r["error"]],
        verification="generated" if live else "executed" if args.execute else "replayed",
    )


if __name__ == "__main__":
    try:
        with warnings.catch_warnings():
            # Historical parents can emit the same parser warning on every
            # candidate. Don't echo source excerpts into the terminal.
            warnings.simplefilter("ignore", SyntaxWarning)
            print(json.dumps(run(), ensure_ascii=False))
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        RuntimeError,
        IndexError,
        OverflowError,
        SubprocessError,
    ) as exc:
        # Neither source code nor the ticket should accidentally enter CI logs.
        sys.exit(
            f"Preview failed ({type(exc).__name__}). Check the local prerequisites, inputs and digest."
        )
