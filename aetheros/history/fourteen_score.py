"""Frozen candidate audit, grammar-only ablation and held-out scoring."""

import ast
from collections import Counter
import re
import sys
from statistics import median

from . import fourteen as run
from .admission import require
from .admit_runner import fingerprint

CONTROL = "grammar_only"


def same(a, b):
    require(fingerprint(a) == fingerprint(b), "evidence mismatch")


def match_replay(replayed, recorded, sources):
    """Verify the exact source under either native or 3.12 AST serialization."""
    attempts = []
    for new, old, source in zip(replayed["attempts"], recorded["attempts"], sources, strict=True):
        require(new["module"] == run.digest(source.encode()), "candidate source mismatch")
        if new["ast"] != old["ast"] and sys.version_info >= (3, 13):
            # Python 3.13 stopped including empty lists in ast.dump by default.
            legacy = ast.dump(ast.parse(source), show_empty=True)
            new = dict(new, ast=run.digest(legacy.encode()))
        attempts.append(new)
    same(dict(replayed, attempts=attempts), recorded)


def baseline(item, execute):
    """Use the same budget and stop rule, with the model slot removed."""
    pool = item.pool()
    attempts = []
    options = []
    while len(attempts) < run.BUDGET:
        candidate = run.search.next_option(pool, attempts)
        if candidate is None:
            break
        rows = execute(candidate, len(attempts))
        attempts.append(run.attempt(item, candidate, "grammar", rows))
        options.append(candidate)
        if len(attempts) >= 2 and run.select(attempts) is not None:
            break
    selected = run.select(attempts)
    return dict(attempts=attempts, selected=selected), None if selected is None else options[
        selected
    ]


def ablate(roots, plan):
    run.validate(plan)
    results = {}
    for t in run.tasks():
        k = t["id"]
        item = run.public(roots, t, plan["controls"][k])

        def execute(opt, index):
            return run.ft.trace(opt.code, item.driver, item.rows)

        results[k], _ = baseline(item, execute)
    return dict(plan=fingerprint(plan), runs=results)


def check(plan, frozen, control):
    profiles = run.validate(plan)
    require(frozen["plan"] == control["plan"] == fingerprint(plan), "wrong experiment")
    require(list(frozen["batch"]) == [p.arm for p in profiles], "missing model arm")
    arms = {**frozen["batch"], CONTROL: control}
    for arm, group in arms.items():
        require(list(group["runs"]) == list(run.CASES), "unpaired task set")
        if arm != CONTROL:
            session = group["session"]
            require(
                session["exited"] is True
                and session["removed"] is True
                and session["arm"] == arm
                and re.fullmatch("[a-f0-9]{64}", session["session_sha256"]),
                "invalid model session",
            )
        for k, row in group["runs"].items():
            if arm != CONTROL:
                turn = row["turn"]
                require(
                    turn["version"] == session["version"]
                    and fingerprint({n: v for n, v in turn.items() if n != "sha256"})
                    == turn["sha256"],
                    "turn mismatch",
                )
                profile = next(p for p in profiles if p.arm == arm)
                require(turn["model"] == profile.pin, "different model")
            h = row["attempts"]
            require(
                2 <= len(h) <= run.BUDGET and len({x["ast"] for x in h}) == len(h),
                "budget or duplicate",
            )
            same(row["selected"], run.select(h))
            c = plan["controls"][k]
            expected = [c["after"][i] for i in c["public"]]
            for i, attempt in enumerate(h):
                require(
                    attempt["origin"]
                    == ("model" if i == 0 and arm != CONTROL and not row["error"] else "grammar"),
                    "invalid attribution",
                )
                same(attempt["failed"], run.ft.failures(attempt["events"], expected))
    return profiles, arms


def rebuild(roots, plan, frozen, control, execute=False):
    profiles, arms = check(plan, frozen, control)
    clients = {p.arm: run.models.transport(p) for p in profiles}
    winners = {arm: {} for arm in arms}
    for task in run.tasks():
        k = task["id"]
        ctl = plan["controls"][k]
        if execute:
            same(run.controls(run.repo(roots, task), task), ctl)
        item = run.public(roots, task, ctl)
        for arm, group in arms.items():
            row = group["runs"][k]
            sources = []

            def probe(opt, index):
                sources.append(opt.code)
                return (
                    run.ft.trace(opt.code, item.driver, item.rows)
                    if execute
                    else row["attempts"][index]["events"]
                )

            if arm == CONTROL:
                replay, winner = baseline(item, probe)
            else:
                replay, winner = run.solve(item, clients[arm], arm, row["turn"], probe)
            match_replay(replay, row, sources)
            if winner is not None:
                winners[arm][k] = winner
    return winners


def grade(roots, plan, frozen, control, execute=False):
    # Rebuild and verify every public decision before executing any winner.
    winners = rebuild(roots, plan, frozen, control, execute)
    grades = {}
    for arm, items in winners.items():
        grades[arm] = {}
        for key, opt in items.items():
            case = run.CASES[key]
            rows = [case.rows[i] for i in plan["controls"][key]["hidden"]]
            grades[arm][key] = run.observe(opt.code, case.driver, rows)
    return dict(seal=fingerprint([frozen, control]), results=grades)


def report(plan, frozen, control, grades):
    _, arms = check(plan, frozen, control)
    require(
        grades["seal"] == fingerprint([frozen, control])
        and grades["results"].keys() == arms.keys(),
        "wrong grade seal or arms",
    )
    outcomes = {}
    totals = {}
    for arm, group in arms.items():
        tests = grades["results"][arm]
        require(
            set(tests) == {k for k, r in group["runs"].items() if r["selected"] is not None},
            "missing or extra grades",
        )
        counts = Counter(
            dict(
                tasks=0,
                calls=0,
                valid_model_edit=0,
                model_public=0,
                selected_model_pass=0,
                selected_grammar_pass=0,
                passed=0,
                recovered_execution=0,
                public_pass=0,
                hidden_rows=0,
            )
        )
        latency = []
        for k, row in group["runs"].items():
            hist = row["attempts"]
            first = hist[0]
            index = row["selected"]
            counts["tasks"] += 1
            counts["executions"] += len(hist)
            if arm != CONTROL:
                turn = row["turn"]
                counts["calls"] += 1
                counts.update(turn["usage"])
                latency.append(turn["elapsed_ms"])
                counts["valid_model_edit"] += int(first["origin"] == "model")
                counts["model_public"] += int(first["origin"] == "model" and not first["failed"])
            mismatch = None
            origin = None
            if index is not None:
                origin = hist[index]["origin"]
                counts["public_pass"] += 1
                c = plan["controls"][k]
                expected = [c["after"][i] for i in c["hidden"]]
                mismatch = sum(
                    fingerprint(r) != fingerprint(e)
                    for r, e in zip(tests[k], expected, strict=True)
                )
                counts["hidden_rows"] += len(expected)
                if mismatch == 0:
                    counts["passed"] += 1
                    counts["selected_" + origin + "_pass"] += 1
                    counts["recovered_execution"] += int(
                        first["origin"] == "model" and bool(first["failed"])
                    )
            outcomes.setdefault(k, {})[arm] = dict(
                first=row.get("error") or ("wrong_result" if first["failed"] else "passed_public"),
                executions=len(hist),
                selected=index,
                origin=origin,
                hidden_failed=mismatch,
                passed=mismatch == 0,
            )
        totals[arm] = dict(
            counts, inference_ms=sum(latency), median_ms=median(latency) if latency else None
        )
    paired = {}
    for arm in frozen["batch"]:
        paired[arm] = {}
        for other in arms:
            if other == arm:
                continue
            paired[arm][other] = dict(
                gains=[
                    k for k, r in outcomes.items() if r[arm]["passed"] and not r[other]["passed"]
                ],
                losses=[
                    k for k, r in outcomes.items() if not r[arm]["passed"] and r[other]["passed"]
                ],
            )
    return dict(scope="given_function", totals=totals, paired=paired, outcomes=outcomes)
