"""R4-20 offline comparison. Generation, sealed grading and model-free verification are separate."""

import argparse
import asyncio
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aetheros.history import (
    eighteen_score,
    twenty,
    twenty_audit,
    twenty_review,
    twenty_score,
)
from aetheros.history.admission import require, save_new
from aetheros.history.admit_runner import fingerprint
from aetheros.history.fourteen_score import same
from aetheros.workbench import (
    compact_agent,
    decision_events,
    grounded_revision,
    guided_agent,
    linked_jobs,
)
from aetheros.workbench.local_repository import Repository
from scripts import aetheros_nineteen as controls


SUPPLEMENTS = twenty_review.SUPPLEMENTS


def solver(compact, guided):
    require(not (compact and guided), "choose one expression policy")
    if guided:
        return guided_agent
    return compact_agent if compact else twenty.model


def evaluate(repo, ticket_file, output, *, compact=None, guided=False):
    if compact is None and not guided:
        guided = linked_jobs.PREFERRED_POLICY == "guided"
        compact = linked_jobs.PREFERRED_POLICY == "compact"
    return controls.evaluate(repo, ticket_file, output, solver=solver(compact, guided))


def verify_steps(summary, events):
    """The portable timeline omits raw proposals but must match every scored action."""
    edits = [e for e in events if e["origin"] == "model" and e["round"]]
    steps = summary.get("steps", [])
    require(len(steps) == len(edits), "missing edit outcome")
    for s, e in zip(steps, edits, strict=True):
        same(
            [s[name] for name in ("round", "executed", "error", "failed", "regressed")],
            [e["round"], e["executed"], e["error"], e.get("failed", 0), e.get("regressed", 0)],
        )
    if summary["decision"]["origin"] == "model":
        same(steps[-1]["anchors"], [a["at"] for a in summary["anchors"]])


def compare_smoke(job, report, *, compact=False, guided=False):
    """Separate synthetic smoke test. Neither arm contributes to development scores."""
    require(
        job.get("expression")
        and job.get("compact", False) is compact
        and job.get("guided", False) is guided
        and job["policy"] == solver(compact, guided).VERSION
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
    verify_steps(summary, turns)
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


def smoke(folder, *, compact=False, guided=False):
    from scripts import aetheros_linked_smoke as fixture

    solver(compact, guided)
    folder.mkdir(mode=0o700)
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        job = fixture.exercise(
            root, "q8", expression=not (compact or guided), compact=compact, guided=guided
        )
        save_new(folder / "workbench.json", job)
        ticket = root / "ticket.json"
        save_new(ticket, dict(issue=fixture.ISSUE, examples=fixture.EXAMPLES))
        evaluate(
            Repository.open(root / "billing"),
            ticket,
            folder / "evaluation.json",
            compact=compact,
            guided=guided,
        )
        return observed_smoke(folder, compact, guided=guided)


def observed_smoke(folder, compact, *, guided=False):
    """Record an actual failure separately. A matching refusal cannot promote the policy."""
    job = twenty.load(folder / "workbench.json")
    report = twenty.load(folder / "evaluation.json")
    decision = report["arms"]["agent"]
    (attempt,) = job["attempts"]
    same(attempt["summary"]["decision"], decision)
    require(
        job["revision"] == report["revision"]
        and job["policy"] == decision["policy"]
        and job["policy"] == solver(compact, guided).VERSION
        and bool(job.get("compact")) == compact
        and bool(job.get("guided")) == guided
        and job.get("expression")
        and report["scope"] == "public_only"
        and report["model"] == twenty.base.MODEL.pin
        and set(report["arms"]) == set(report["events"]) == set(twenty.prior.ARMS),
        "smoke receipt mismatch",
    )
    for name, arm in report["arms"].items():
        same(arm["counts"], decision_events.counts(report["events"][name]))
    passed = job["status"] == "passed"
    if passed:
        compare_smoke(job, report, compact=compact, guided=guided)
    else:
        require(job["status"] in ("failed", "invalid"), "unfinished smoke")
        verify_steps(attempt["summary"], report["events"]["agent"])
        if job["status"] == "invalid":
            require(not decision["patch"] and "after" not in attempt, "invalid smoke status")
    return dict(
        scope="synthetic_only",
        policy=decision["policy"],
        passed=passed,
        matched=True,
        status=job["status"],
        origin=decision["origin"],
        counts=decision["counts"],
        patch=decision["patch"],
        revision=job["revision"],
    )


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
    parser.add_argument(
        "--scope",
        choices=["primary", "diagnostic", *SUPPLEMENTS],
        help="evaluate and smoke use the workbench default. Experiments default to primary.",
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument("--folder", type=Path, default=twenty.EV)
    parser.add_argument("--ticket", type=Path)
    args = parser.parse_args()
    if args.scope is None:
        args.scope = (
            linked_jobs.PREFERRED_POLICY
            if args.mode in ("evaluate", "smoke") and linked_jobs.PREFERRED_POLICY in SUPPLEMENTS
            else "primary"
        )
    if args.scope == "diagnostic" and args.mode not in ("run", "score"):
        parser.error("diagnostic scope applies only to run and score")
    if args.scope in SUPPLEMENTS and args.mode in ("check", "replay", "verify", "regression"):
        parser.error("this command checks all registered groups")
    compact, guided = args.scope == "compact", args.scope == "guided"
    if args.mode == "smoke":
        require(
            args.output and not args.repositories and not args.ticket,
            "provide a new output directory only",
        )
        return smoke(args.output, compact=compact, guided=guided)
    if args.mode == "evaluate":
        require(
            len(args.repositories) == 1 and args.output and args.ticket,
            "provide one repository, a public --ticket and a new --output",
        )
        return evaluate(
            Repository.open(args.repositories[0]),
            args.ticket,
            args.output,
            compact=compact,
            guided=guided,
        )
    return asyncio.run(batch(args))


async def batch(args):
    old = twenty.legacy()
    supplement_driver = SUPPLEMENTS.get(args.scope)
    if args.mode == "register":
        require(args.output, "choose a new registration file")
        registration = (supplement_driver or twenty).register(old)
        save_new(args.output, registration)
        return dict(registration=fingerprint(registration))
    plan = twenty.load(twenty.EV / "plan.json")
    twenty.validate(plan, old)
    if supplement_driver:
        supplement = twenty.load(supplement_driver.EV / "plan.json")
        supplement_driver.validate(old, supplement)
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
        if supplement_driver:
            return dict(
                seal=await supplement_driver.run(roots, old, supplement, args.folder, args.output)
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
            await supplement_driver.score(roots, old, supplement, data)
            if supplement_driver
            else await twenty_score.score(roots, old, plan, data, args.scope)
        )
        save_new(output, result)
        return result["metrics"]
    if args.mode == "compare":
        require(args.output and not args.output.exists(), "choose a new comparison file")
        data = twenty.load(args.folder / args.scope / "frozen.json")
        report = twenty.load(args.folder / args.scope / "report.json")
        index = twenty_audit.index(roots, old)
        if supplement_driver:
            comparison = supplement_driver.comparison(old, supplement, data, report, index)
        else:
            same(report, twenty_score.summarize(old, plan, data, report["grades"], "primary"))
            comparison = twenty_audit.comparison(old, plan, data, report, index)
        save_new(args.output, comparison)
        return comparison["paired"]
    twenty_review.check_files(args.folder)
    execute = args.mode == "verify"
    replay = args.mode != "check"
    search = twenty_audit.index(roots, old) if replay else None
    review = twenty_review.derived(old, args.folder, observed_smoke, search)
    same(review, twenty.load(args.folder / "review.json"))
    require(review["preferred_policy"] == linked_jobs.PREFERRED_POLICY, "default drift")
    if replay:
        await eighteen_score.score(roots, old.plan, old.frozen, old.report, execute=execute)
    metrics = {}
    for scope in twenty_review.GROUPS:
        recorded = twenty.load(args.folder / scope / "report.json")
        if replay:
            data = twenty.load(args.folder / scope / "frozen.json")
            if scope in SUPPLEMENTS:
                supplement = twenty.load(args.folder / scope / "plan.json")
                await SUPPLEMENTS[scope].score(roots, old, supplement, data, recorded, execute)
            else:
                await twenty_score.score(roots, old, plan, data, scope, recorded, execute)
        metrics[scope] = recorded["metrics"]
    if replay:
        from aetheros.history import twenty_regression
        from scripts.aetheros_seventeen import check, trial

        results = twenty_regression.check(roots, old, check(trial, ""), execute=execute)
        archived = twenty.load(args.folder / "regression.json")
        if not execute:
            for row in archived["mapping"]:
                row.pop("public", None)
                row.pop("hidden", None)
        same(results, archived)
    return dict(
        mode=args.mode,
        preferred_policy=review["preferred_policy"],
        metrics=metrics,
        funnel=review["funnel"],
        synthetic={name: review["groups"][name]["smoke"] for name in twenty_review.PAIRED},
        compact_gates=review["compact_decision"]["gates"],
        gates=review["decision"]["gates"],
    )


if __name__ == "__main__":
    result = main()
    print(json.dumps(result, ensure_ascii=False))
    if result.get("scope") == "synthetic_only" and not result["passed"]:
        raise SystemExit(1)
