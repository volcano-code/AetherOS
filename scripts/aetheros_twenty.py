"""R4-20 offline comparison. Generation, sealed grading and model-free verification are separate."""

import argparse
import asyncio
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aetheros.history import compact_trial, eighteen_score, twenty, twenty_audit, twenty_score
from aetheros.history.admission import require, save_new
from aetheros.history.admit_runner import fingerprint
from aetheros.history.fourteen_score import same
from aetheros.workbench import compact_agent, decision_events, grounded_revision
from aetheros.workbench.local_repository import Repository
from scripts import aetheros_nineteen as controls


def evaluate(repo, ticket_file, output, *, compact=False):
    return controls.evaluate(
        repo, ticket_file, output, solver=compact_agent if compact else twenty.model
    )


def compare_smoke(job, report, *, compact=False):
    """Separate synthetic smoke test. Neither arm contributes to development scores."""
    require(
        job.get("expression")
        and job.get("compact", False) is compact
        and job["policy"] == (compact_agent if compact else twenty.model).VERSION
        and job["status"] == "passed"
        and report["scope"] == "public_only"
        and job["revision"] == report["revision"]
        and report["model"] == twenty.base.MODEL.pin,
        "wrong synthetic pair",
    )
    (attempt,) = job["attempts"]
    summary = attempt["summary"]
    d = summary["decision"]
    decisions, events = report["arms"], report["events"]
    require(set(decisions) == set(events) == set(twenty.prior.ARMS), "missing arms")
    same(d, decisions["agent"])
    require(
        d["origin"] == "model"
        and d["alias_grounded"]
        and d["status"] == "public_pass"
        and d["patch"] == fingerprint(attempt["diff"])
        and d["policy"] == job["policy"]
        and {s["at"][0] for s in summary["anchors"]} == {"A", "B"}
        and all(s["role"] == "return" for s in summary["anchors"])
        and not {"code", "edits", "proofs", "turn", "events"} & attempt.keys(),
        "changed expression candidate",
    )
    for arm, decision in decisions.items():
        rows = events[arm]
        same(decision["counts"], decision_events.counts(rows))
        require(decision["input_sha256"] == d["input_sha256"], "different input")
        if arm != "agent":
            require(
                decision["policy"] == grounded_revision.VERSION
                and all(e["origin"] == "grammar" for e in rows),
                "changed control",
            )
    turns = events["agent"]
    require(
        decisions["rules"]["location_sha256"] == d["location_sha256"]
        and len(turns) == len(d["prompts"]) == len({e["receipt"] for e in turns})
        and turns[0]["stage"] == "diagnose"
        and turns[-1]["executed"]
        and not turns[-1]["error"]
        and turns[-1]["patch"] == d["patch"]
        and d["counts"]["rule_executions"] == 0,
        "unpaired execution",
    )
    before, after = attempt["before"], attempt["after"]
    require(
        before["run"] != after["run"]
        and before["suite"] == after["suite"]
        and before["backend"] == after["backend"]
        and before["image"] == after["image"]
        and before["failed"] == before["total"] == after["total"] == 2
        and before["skipped"] == after["skipped"] == after["failed"] == 0
        and set(after["modules"]) == {"orders.py", "fees.py"},
        "synthetic suite drift",
    )


def smoke(folder, *, compact=False):
    from scripts import aetheros_linked_smoke as fixture

    folder.mkdir(mode=0o700)
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        job = fixture.exercise(root, "q8", expression=not compact, compact=compact)
        save_new(folder / "workbench.json", job)
        ticket = root / "ticket.json"
        save_new(ticket, dict(issue=fixture.ISSUE, examples=fixture.EXAMPLES))
        result = evaluate(
            Repository.open(root / "billing"), ticket, folder / "evaluation.json", compact=compact
        )
        compare_smoke(job, result, compact=compact)
        return dict(scope="synthetic_only", matched=True, revision=job["revision"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode",
        choices=[
            "register",
            "run",
            "score",
            "check",
            "replay",
            "verify",
            "evaluate",
            "smoke",
            "regression",
            "compare",
        ],
    )
    parser.add_argument("repositories", nargs="*", type=Path)
    parser.add_argument("--scope", choices=["primary", "diagnostic", "compact"], default="primary")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--folder", type=Path, default=twenty.EV)
    parser.add_argument("--ticket", type=Path)
    args = parser.parse_args()
    if args.scope == "diagnostic" and args.mode not in ("run", "score"):
        parser.error("diagnostic scope applies only to run and score")
    if args.scope == "compact" and args.mode in ("check", "replay", "verify", "regression"):
        parser.error("this command checks all registered groups")
    compact = args.scope == "compact"
    if args.mode == "smoke":
        require(
            args.output and not args.repositories and not args.ticket,
            "provide a new output directory only",
        )
        return smoke(args.output, compact=compact)
    if args.mode == "evaluate":
        require(
            len(args.repositories) == 1 and args.output and args.ticket,
            "provide one repository, a public --ticket and a new --output",
        )
        return evaluate(
            Repository.open(args.repositories[0]), args.ticket, args.output, compact=compact
        )
    return asyncio.run(batch(args))


async def batch(args):
    old = twenty.legacy()
    compact = args.scope == "compact"
    if args.mode == "register":
        require(args.output, "choose a new registration file")
        registration = (compact_trial if compact else twenty).register(old)
        save_new(args.output, registration)
        return dict(registration=fingerprint(registration))
    plan = twenty.load(twenty.EV / "plan.json")
    twenty.validate(plan, old)
    if compact:
        supplement = twenty.load(compact_trial.EV / "plan.json")
        compact_trial.validate(old, supplement)
    roots = {p.name.removesuffix(".git"): p for p in args.repositories}
    if args.mode != "check":
        require(
            len(roots) == len(args.repositories) == 4
            and set(roots) == {t["repo"] for t in twenty.base.tasks()},
            "provide the four pinned local Git roots",
        )
    if args.mode == "regression":
        from aetheros.history import twenty_regression
        from scripts.aetheros_seventeen import check, trial

        require(not args.output or not args.output.exists(), "existing diagnostic report")
        results = twenty_regression.check(roots, old, check(trial, ""), execute=True)
        if args.output:
            save_new(args.output, results)
        else:
            same(results, twenty.load(args.folder / "regression.json"))
        return results
    if args.mode == "run":
        require(args.output and not args.output.exists(), "choose a new batch directory")
        if compact:
            return dict(
                seal=await compact_trial.run(roots, old, supplement, args.folder, args.output)
            )
        if args.scope == "diagnostic":
            # The given-target diagnosis cannot silently replace or precede the primary run.
            primary = twenty.load(args.folder / "primary" / "frozen.json")
            report = twenty.load(args.folder / "primary" / "report.json")
            same(report, twenty_score.summarize(old, plan, primary, report["grades"], "primary"))
        return dict(seal=await twenty.run(roots, old, plan, args.scope, args.output))
    if args.mode == "score":
        folder = args.folder / args.scope
        output = folder / "report.json"
        require(not output.exists(), "existing grades")
        data = twenty.load(folder / "frozen.json")
        result = (
            await compact_trial.score(roots, old, supplement, data)
            if compact
            else await twenty_score.score(roots, old, plan, data, args.scope)
        )
        save_new(output, result)
        return result["metrics"]
    if args.mode == "compare":
        require(args.output and not args.output.exists(), "choose a new comparison file")
        data = twenty.load(args.folder / args.scope / "frozen.json")
        report = twenty.load(args.folder / args.scope / "report.json")
        index = twenty_audit.index(roots, old)
        if compact:
            comparison = compact_trial.comparison(old, supplement, data, report, index)
        else:
            same(report, twenty_score.summarize(old, plan, data, report["grades"], "primary"))
            comparison = twenty_audit.comparison(old, plan, data, report, index)
        save_new(args.output, comparison)
        return comparison["paired"]
    execute = args.mode == "verify"
    if args.mode != "check":
        await eighteen_score.score(roots, old.plan, old.frozen, old.report, execute=execute)
    metrics = {}
    for scope in ("primary", "diagnostic"):
        data = twenty.load(args.folder / scope / "frozen.json")
        recorded = twenty.load(args.folder / scope / "report.json")
        same(recorded, twenty_score.summarize(old, plan, data, recorded["grades"], scope))
        if args.mode != "check":
            await twenty_score.score(roots, old, plan, data, scope, recorded, execute)
        metrics[scope] = recorded["metrics"]
    supplement = twenty.load(compact_trial.EV / "plan.json")
    data = twenty.load(args.folder / "compact" / "frozen.json")
    recorded = twenty.load(args.folder / "compact" / "report.json")
    same(recorded, compact_trial.summarize(old, supplement, data, recorded["grades"]))
    if args.mode != "check":
        await compact_trial.score(roots, old, supplement, data, recorded, execute)
    metrics["compact"] = recorded["metrics"]
    return metrics


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False))
