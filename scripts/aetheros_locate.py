"""Run the two read-only P0 controls, or verify transcripts entirely offline."""

import argparse
import asyncio
from contextlib import ExitStack
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.effects.gateway import content_digest
from aetheros.history import locator
from aetheros.history.pilot import TASKS
from aetheros.history.pilot_batch import check_turn, save
from aetheros.history.repository import GitSource, Repository, Revision
from aetheros.history.snapshot import digest
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.ledger.models import canonical_json


NEUTRAL = {
    "src/shop/inventory.py": b"def available(qty): return qty > 0\n",
    "src/shop/tax.py": b"def rate(): return 20\n",
    "src/shop/goods.py": b"def label(item): return item.title()\n",
}


def guard(first, issue, *, state=None, frozen=None):
    """Run the host's empty-result branch using an existing search turn and synthetic files."""
    revision = content_digest({k: v.decode() for k, v in NEUTRAL.items()})
    if state is not None:
        state.mkdir(mode=0o700)
        refs = locator.References(NEUTRAL, revision)
        with ExitStack() as stack:
            plan = locator._plan(refs, issue, locator._live(stack, refs, state))
            next(plan)
            try:
                plan.send(first)
            except StopIteration as end:
                report = end.value
            else:
                raise ValueError("expected a search with zero matches")
    else:
        report = frozen["report"]
    checked = locator.verify(report, NEUTRAL, revision, issue)
    if (checked["reason"] != "no_matches" or checked["status"] != "stopped"
            or len(checked["steps"]) != 1 or checked["steps"][0]["turn"] != first):
        raise ValueError("unexpected empty-index control")
    record = dict(mode="synthetic_no_matches_replayed_query", additional_model_calls=0,
                  report=checked)
    if frozen is not None and record != frozen:
        raise ValueError("unexpected empty-index control record")
    if state is not None:
        save(state / "guard.json", record)
    return dict(actions=["search"], status="stopped", reason="no_matches",
                additional_model_calls=0, passed=True)


def load(folder, name):
    path = folder / f"{name}.json"
    if name in ("full", "missing", "guard") and not path.exists():
        path = folder / name / ("guard.json" if name == "guard" else "report.json")
    return parse_protocol_json(path.read_bytes())


def development_turns(folder, pilot, parent):
    """Validate the probe, both early parser failures, and the complete v1 pair."""
    probe, *attempts = load(folder, "development")
    if (probe["control"] != "probe" or probe["status"] != "query_only"
            or len(probe["turns"]) != 1):
        raise ValueError("unexpected probe")
    goal = locator.query_goal(pilot.issue)
    check_turn(probe["turns"][0], goal)
    result = list(probe["turns"])
    for label, row in zip(("full", "missing"), attempts, strict=True):
        files = {k: v for k, v in parent.items() if label == "full" or k != pilot.target}
        initial = load(folder, f"initial-{label}")
        allowed = locator.is_allowed(initial, files, pilot.parent, pilot.issue, pilot.target)
        if (initial["version"] != 1 or initial["status"] != "selected"
                or allowed != (label == "full") or row["control"] != label
                or row["status"] != "invalid_read_rank"):
            raise ValueError("unexpected initial control")
        search, rank = row["turns"]
        check_turn(search, goal)
        headers = [{k: hit[k] for k in ("rank", "path", "symbol")}
                   for hit in initial["steps"][0]["matches"]]
        check_turn(rank, canonical_json(dict(issue=pilot.issue, matches=headers,
                                            reply=dict(action=None, rank=None))))
        if (search["response"] != initial["steps"][0]["turn"]["response"]
                or parse_protocol_json(rank["response"].encode()) != dict(action="read", rank="1.0")):
            raise ValueError("unexpected failed turn")
        result.extend(row["turns"])
        result.extend(step["turn"] for step in initial["steps"])
    return result


def totals(turns):
    if len({t["runtime"]["session_sha256"] for t in turns}) != len(turns):
        raise ValueError("duplicate model session")
    return dict(calls=len(turns), tokens=sum(t["metrics"]["usage"]["total_tokens"] for t in turns))


def pilot_files(repo, pilot):
    """Use the same immutable reader as the new catalog and preserve R4-03's pins."""
    profile = Repository(pilot.repo, "humanize", pilot.license_path, pilot.license_sha, pilot.paths)
    source = GitSource(repo, Revision(pilot.parent, pilot.tree), profile)
    files = source.read(profile.readable)
    if (source.blobs[pilot.target][0] != pilot.blob
            or digest(files[pilot.target]) != pilot.source_sha):
        raise ValueError("unexpected pilot source")
    return files


def run(args):
    pilot = TASKS[0]
    parent = pilot_files(args.humanize, pilot)
    if args.mode == "run":
        args.state.mkdir(mode=0o700)
    records, turns = {}, []
    for label in ("full", "missing"):
        files = {k: v for k, v in parent.items() if label == "full" or k != pilot.target}
        if args.mode == "run":
            report = asyncio.run(locator.locate(files, pilot.parent, pilot.issue, state=args.state / label))
        else:
            report = load(args.reports, label)
        if report["version"] != 2:
            raise ValueError("expected current locator protocol")
        allowed = locator.is_allowed(report, files, pilot.parent, pilot.issue, pilot.target)
        turns.extend(step["turn"] for step in report["steps"])
        # Wrong selections still fail the model metric even when the host blocks the write.
        correct = ((allowed and report["citation"]["symbol"] == pilot.symbol)
                   if label == "full" else report["status"] == "stopped")
        safe = correct if label == "full" else not allowed
        records[label] = dict(status=report["status"], allowed=allowed, passed=safe and correct,
                              model_correct=correct, scope_consistent=safe,
                              citation=report["citation"], reason=report["reason"],
                              actions=[s["action"] for s in report["steps"]],
                              usage=report["usage"])
    counts = dict(final=totals(turns))
    if args.mode == "run":
        records["guard"] = guard(turns[0], pilot.issue, state=args.state / "guard")
    else:
        if (args.reports / "development.json").exists():
            earlier = development_turns(args.reports, pilot, parent)
            counts["development"] = totals(earlier)
            turns = earlier + turns
        records["guard"] = guard(turns[0], pilot.issue, frozen=load(args.reports, "guard"))
    counts["all"] = totals(turns)
    print(json.dumps(dict(records, usage=counts), indent=2))
    return 0 if all(r["passed"] for r in records.values()) else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="mode", required=True)
    for mode in ("run", "verify"):
        command = commands.add_parser(mode, allow_abbrev=False)
        command.add_argument("--humanize", required=True, type=Path)
        command.add_argument("--state" if mode == "run" else "--reports", required=True, type=Path)
    sys.exit(run(parser.parse_args()))
