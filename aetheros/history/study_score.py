"""Independent scoring after the last seal. Summaries derive from all registered rows."""

from dataclasses import asdict
from math import ceil, sqrt
import re

from aetheros.workbench import autopilot, repair_feedback as feedback
from statistics import median

from . import eighteen, repair_study as study, study_protocol as protocol, twentyone
from .admission import require
from .admit_runner import fingerprint
from .fourteen_score import same
from .seventeen_score import grade, located
from .twenty import load


def wilson(yes, n):
    require(type(yes) is type(n) is int and 0 <= yes <= n, "denominator")
    if not n:
        return None
    z = 1.959963984540054
    p = yes / n
    mid = p + z * z / (2 * n)
    margin = z * sqrt((p * (1 - p) + z * z / (4 * n)) / n)
    return [
        round(min(1.0, max(0.0, (mid + sign * margin) / (1 + z * z / n))), 4) for sign in (-1, 1)
    ]


def check_feedback(ticket, audit):
    """Rebuild model-visible feedback, including the facts omitted from the public summary.

    Program and AST digests are commitments here. Full replay also rebuilds those from Git.
    """
    arm = audit["arms"]["agent"]
    study.validate_recovery(arm)
    steps = arm.get("correction", {}).get("records", [])
    if not steps:
        return
    location = audit["location"]
    hit = location["probes"][location["choice"]]
    enriched = study.policy.ground(ticket, hit)
    require((enriched is not ticket) == arm["decision"]["alias_grounded"], "alias changed")
    ticket = enriched
    before = hit["observations"]
    batch = fingerprint([asdict(ticket), hit["sites"], before])
    broken = set(feedback.failures(before, ticket.expected))
    history = []
    model = [t for t in arm["attempts"] if t["origin"] == "model"]
    for step, trial in zip(steps, model, strict=True):
        after = trial["events"]
        paths = [feedback._path(r) for r in after]
        require(
            len(paths) == len(ticket.inputs)
            and all(re.fullmatch(r"[a-f0-9]{64}", step[f]) for f in ("program", "syntax")),
            "incomplete trace",
        )
        failed = feedback.failures(after, ticket.expected)
        facts = dict(
            batch=batch,
            patch=trial["patch"],
            edit=fingerprint(trial["edits"]),
            program=step["program"],
            syntax=step["syntax"],
            edits=[
                dict(at=feedback.short(e["at"], 32), new=feedback.short(e["new"], 196))
                for e in trial["edits"]
            ],
            outputs=fingerprint([r["value"] for r in after]),
            paths=fingerprint(paths),
            trace=fingerprint(after),
            broken=failed,
            passing=sorted(set(range(len(after))) - set(failed)),
            regressed=sorted(set(failed) - broken),
            repaired=sorted(broken - set(failed)),
            cases=[feedback._case(ticket, i, after[i], paths[i]) for i in failed],
        )
        receipt = fingerprint(facts)
        same(
            step,
            dict(
                feedback.public_summary(facts),
                receipt=receipt,
                round=step["round"],
                request=step["request"],
                uses=history[-1]["receipt"] if history else None,
                progress=feedback.progress(history, facts),
                focus=arm["focus"][step["round"] - 1]["axis"],
            ),
        )
        history.append(dict(facts, receipt=receipt))


def timeline(arm):
    """A compact trace for demos. Hide code, examples, model text and test output."""
    links = {s["round"]: s for s in arm.get("correction", {}).get("records", [])}
    steps = []
    for e in arm["events"]:
        index = e["round"]
        link = links.get(index, {}) if e["origin"] == "model" else {}
        focus = {}
        if e["stage"] == "diagnose":
            execution = "diagnosis"
        elif not e["executed"]:
            execution = "static_reject"
        elif e["error"] == "incomplete_execution":
            execution = "incomplete"
        else:
            execution = "public_fail" if e["failed"] else "public_pass"
        if e["stage"] in ("edit", "correct") and arm.get("correction") and arm["focus"]:
            focus = arm["focus"][index - 1]
        steps.append(
            dict(
                stage=e["stage"],
                round=index,
                origin=e["origin"],
                execution=execution,
                error=e["error"],
                failed=e.get("failed"),
                regressed=e.get("regressed"),
                patch=e.get("patch"),
                strategy=focus.get("axis"),
                fields=focus.get("fields", []),
                uses=focus.get("uses"),
                feedback=link.get("receipt"),
                progress=link.get("progress"),
                tokens=e.get("usage", {}).get("total_tokens", 0),
                elapsed_ms=e.get("elapsed_ms", 0),
            )
        )
    return steps


def explain(batch, report, key):
    require(
        key in report["registered"] and report["seal"] == fingerprint(batch),
        "unknown task or wrong archive",
    )
    audit = batch["records"][key]["audit"]
    row = report["rows"][key]
    return dict(
        task=key,
        repo=row["repo"],
        scope=report["scope"],
        public=row["public"],
        hidden=row["hidden"],
        timing=batch["records"][key]["timing"],
        comparison={
            name: dict(status=r["status"], source=r["source"], recovered=r["recovered"])
            for name, r in row["arms"].items()
        },
        agent=timeline(audit["arms"]["agent"]),
    )


def item(a, g, correct):
    decision = a["decision"]
    chosen = decision["origin"]
    public = decision["status"] == "public_pass"
    won = g["status"] == "passed"
    require(
        g["origin"] == (chosen if correct and public else None)
        and (won or g["status"] == "hidden_failed") == bool(public and correct and chosen),
        "inconsistent verdict",
    )
    edits = [e for e in a["events"] if e["origin"] == "model" and e["stage"] != "diagnose"]
    executed = [e for e in edits if e["executed"]]
    failed = bool(executed and executed[0]["error"] == "wrong_result")
    correction = a.get("correction", {})
    rounds = correction.get("records", [])
    if correction:
        study.validate_recovery(a)
    model = won and chosen == "model"
    recovered = bool(model and failed and correction.get("outcome") == "corrected_public")
    constrained = bool(
        model
        and a.get("focus")
        and set(a["focus"][-1].get("fields", [])) - {"expression", "second"}
    )
    rule = won and chosen == "grammar"
    failure = None if won else g["status"]
    if failure in ("no_pass", "invalid"):
        failure = correction.get("outcome") or next(iter(reversed(decision["errors"])), failure)
    if failure == "not_located" and decision["status"] == "ambiguous":
        failure = "ambiguous"
    turns = a["turns"]
    return dict(
        located=bool(correct),
        public=public,
        independent=won,
        model=model,
        rules=rule,
        source=chosen,
        patch=decision["patch"],
        status=g["status"],
        failure=failure,
        requests=len(turns),
        edit_requests=len(edits),
        model_executions=len(executed),
        executed_tasks=bool(executed),
        incomplete=sum(e["error"] == "incomplete_execution" for e in executed),
        first_failed=failed,
        remaining=failed and executed[0]["round"] < study.runtime.ROUNDS,
        recovered=recovered,
        rule_recovery=rule and failed,
        first_execution_won=bool(model and executed and not executed[0]["error"]),
        direct_free=model and not constrained,
        constrained=constrained,
        constrained_recovery=constrained and recovered,
        static_rejects=len(edits) - len(executed),
        execution_chain=[
            dict(
                round=r["round"],
                uses=r["uses"],
                receipt=r["receipt"],
                progress=r["progress"],
                regressions=len(r["regressed"]),
                failures=len(r["broken"]),
            )
            for r in rounds
        ],
        errors=decision["errors"],
        rule_executions=decision["counts"]["rule_executions"],
        prompt_tokens=sum(t["usage"]["prompt_tokens"] for t in turns),
        completion_tokens=sum(t["usage"]["completion_tokens"] for t in turns),
        total_tokens=sum(t["usage"]["total_tokens"] for t in turns),
        model_ms=sum(t["elapsed_ms"] for t in turns),
    )


def totals(rows):
    keys = (
        "located",
        "public",
        "independent",
        "model",
        "rules",
        "requests",
        "edit_requests",
        "model_executions",
        "executed_tasks",
        "incomplete",
        "first_failed",
        "remaining",
        "recovered",
        "rule_recovery",
        "first_execution_won",
        "direct_free",
        "constrained",
        "constrained_recovery",
        "static_rejects",
        "rule_executions",
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
        "model_ms",
    )
    data = {k: sum(row[k] for row in rows) for k in keys}
    require(
        data["independent"] == data["model"] + data["rules"]
        and data["direct_free"] + data["constrained"] == data["model"]
        and data["edit_requests"] == data["model_executions"] + data["static_rejects"]
        and data["total_tokens"] == data["prompt_tokens"] + data["completion_tokens"],
        "incomplete accounting",
    )
    edits = data["edit_requests"]
    times = sorted(r["model_ms"] for r in rows if r["requests"])
    return dict(
        data,
        tasks=len(rows),
        execution_rate=round(data["model_executions"] / edits, 4) if edits else None,
        wilson95=wilson(data["independent"], len(rows)),
        timed_tasks=len(times),
        model_median_ms=median(times) if times else None,
        model_p95_ms=times[ceil(0.95 * len(times)) - 1] if times else None,
    )


def pairs(rows, left, right):
    cells = dict(both=[], neither=[], left_only=[], right_only=[])
    direct = []
    for key, row in rows.items():
        a, b = (row["arms"][arm] for arm in (left, right))
        x, y = a["independent"], b["independent"]
        cells["both" if x and y else "left_only" if x else "right_only" if y else "neither"].append(
            key
        )
        if x and not y and a["source"] == "model":
            direct.append(key)
    return dict(
        cells, net=len(cells["left_only"]) - len(cells["right_only"]), direct_left_only=direct
    )


def summarize(data, plan, batch, grades):
    seal = protocol.validate_seal(data, plan, batch)
    require(list(grades) == plan["tasks"], "cannot omit a task")
    rows = {}
    arms = plan["arms"]
    for key, g in grades.items():
        entry = batch["records"][key]
        t = data["tickets"][key]
        check_feedback(
            autopilot.Ticket(**{k: v for k, v in t.items() if k not in ("repo", "parent")}),
            entry["audit"],
        )
        audit = entry["audit"]["arms"]
        require(list(g["arms"]) == arms, "incomplete treatment")
        results = {
            name: item(
                audit[name], g["arms"][name], g["pure_located" if name == "pure" else "located"]
            )
            for name in arms
        }
        rows[key] = dict(
            repo=data["tickets"][key]["repo"],
            arms=results,
            hidden=g["hidden"],
            public=len(data["tickets"][key]["inputs"]),
            total_ms=entry["timing"]["total_ms"],
        )
    metrics = {name: totals([row["arms"][name] for row in rows.values()]) for name in arms}
    repos = sorted({r["repo"] for r in rows.values()})
    per_repo = {}
    for repo in repos:
        part = {k: v for k, v in rows.items() if v["repo"] == repo}
        per_repo[repo] = dict(
            tasks=len(part),
            wins={
                name: sum(r["arms"][name]["independent"] for r in part.values()) for name in arms
            },
            agent_rules=pairs(part, "agent", "rules"),
        )
    contrasts = {"rules_pure": pairs(rows, "rules", "pure")}
    contrasts.update({"agent_" + n: pairs(rows, "agent", n) for n in arms if n != "agent"})
    dev = plan["scope"] == "development"
    if dev:
        historic = load(twentyone.GUIDED / "report.json")["grades"]
        old = {k for k, v in historic.items() if v["arms"]["agent"]["status"] == "passed"}
        current = {k for k, row in rows.items() if row["arms"]["agent"]["independent"]}
        comparison = dict(prior=sorted(old), lost=sorted(old - current), new=sorted(current - old))
    else:
        comparison = None
    target = plan["target"]
    eligible = (
        len(rows) == target
        and len(per_repo) >= 4
        and max(v["tasks"] for v in per_repo.values()) <= 8
    )
    passed = metrics["agent"]["independent"]
    return dict(
        plan=fingerprint(plan),
        seal=seal,
        scope=plan["scope"],
        tasks=len(rows),
        target=target,
        registered=list(rows),
        hidden=sum(r["hidden"] for r in rows.values()),
        coverage_complete=True,
        target_size_met=eligible,
        goal_met=bool(
            eligible
            and (
                metrics["agent"]["recovered"] >= 2 and not comparison["lost"]
                if dev
                else passed >= 12 and contrasts["agent_rules"]["net"] > 0
            )
        ),
        historical=comparison,
        per_repo=per_repo,
        paired=contrasts,
        metrics=metrics,
        rows=rows,
        grades=grades,
    )


def dev_verification(data, plan, batch, report):
    controls = load(eighteen.EV / "plan.json")
    require(
        plan["scope"] == "development" and data["commitment"] == fingerprint(controls),
        "changed grader",
    )
    grades = report["grades"]
    for t in eighteen.tasks():
        key = t["id"]
        audit = batch["records"][key]["audit"]
        control = controls["controls"][key]
        require(grades[key]["hidden"] == len(control["hidden"]), "lost hidden rows")
        for name, arm in audit["arms"].items():
            loc = audit["pure_location" if name == "pure" else "location"]
            correct = located(t, loc)
            require(
                correct == grades[key]["pure_located" if name == "pure" else "located"],
                "changed location",
            )
            result = grades[key]["arms"][name]
            expected = [control["after"][i] for i in control["hidden"]]
            if arm["status"] == "public_pass" and correct:
                require(len(result["observations"]) == len(expected), "missing observation")
                status = (
                    "passed"
                    if fingerprint(result["observations"]) == fingerprint(expected)
                    else "hidden_failed"
                )
            else:
                require(not result["observations"], "unsubmitted observations")
                status = (
                    "wrong_location" if loc["choice"] is not None and not correct else arm["status"]
                )
            require(result["status"] == status, "changed grade")
    same(report, summarize(data, plan, batch, grades))
    return fingerprint(report)


async def development(data, plan, batch, roots, recorded=None, *, execute=False, cache=None):
    require(data["scope"] == "development", "not disclosed cohort")
    # Complete the public decision replay before entering the independent runner.
    programs = {
        k: values
        async for k, values in protocol.replay(
            data, plan, batch, roots, execute=execute, cache=cache
        )
    }
    controls = load(eighteen.EV / "plan.json")["controls"]
    results = {}
    for task in eighteen.tasks():
        key = task["id"]
        print("grading", key, flush=True)
        results[key] = grade(
            task,
            controls[key],
            batch["records"][key]["audit"],
            programs[key],
            None if recorded is None else recorded["grades"][key],
            cohort=eighteen,
        )
    out = summarize(data, plan, batch, results)
    dev_verification(data, plan, batch, out)
    if recorded is not None:
        same(out, recorded)
    return out
