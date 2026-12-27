"""Paired attribution on the twelve disclosed tasks, never the given-location diagnostics."""

from aetheros.workbench.decision_events import counts
from . import twenty as trial
from .admission import require
from .admit_runner import fingerprint
from .fourteen_score import same
from .seventeen_score import located


def index(roots, old):
    """Recover the target's ranks from the *old* fixed search using only local parent blobs."""
    result = {}
    for task in trial.base.tasks():
        k = task["id"]
        loc = old.frozen["records"][k]["audit"]["location"]
        repo, _ = trial.base.public(task, roots, old.plan)
        (target,) = [
            i
            for i, (cite, *_) in enumerate(repo.index)
            if located(task, dict(choice=0, probes=[dict(sites={"A": cite})]))
        ]
        order = loc["search"]["order"]
        reranked = [order[n] for n in loc["search"]["top"]]
        result[k] = dict(
            parent=task["parent"],
            target=target,
            retrieved=order.index(target) + 1 if target in order else None,
            size=len(order),
            reranked=reranked.index(target) + 1 if target in reranked else None,
        )
    return result


def passed(metrics):
    successes = metrics["direct"] + metrics["fallback"]
    require(
        metrics["tasks"] == len(trial.base.CASES) == 12
        and len(set(successes)) == len(successes) == metrics["independent"]["agent"]
        and set(successes) <= trial.base.CASES.keys()
        and set(metrics["direct"]) <= set(metrics["model_tasks"]) <= trial.base.CASES.keys()
        and len(set(metrics["model_tasks"])) == len(metrics["model_tasks"])
        and metrics["edits"] > 0
        and bool(metrics["model_tasks"]) == bool(metrics["model_executions"])
        and len(metrics["model_tasks"]) <= metrics["model_executions"] <= metrics["edits"],
        "incompatible cohort or attribution",
    )
    return set(successes)


def delta(left, right):
    a, b = passed(left), passed(right)

    def execution(m):
        return m["model_executions"] / m["edits"]

    return dict(
        retained=sorted(a & b),
        gains=sorted(b - a),
        losses=sorted(a - b),
        neither=sorted(set(trial.base.CASES) - a - b),
        execution_delta_pp=round(100 * (execution(right) - execution(left)), 2),
        success_delta_pp=round(100 * (len(b) - len(a)) / right["tasks"], 2),
        goals=dict(
            majority_executable=execution(right) >= 0.5,
            seven_tasks=len(right["model_tasks"]) >= 7,
            no_regression=a <= b,
        ),
    )


def cases(batch, report):
    result = {}
    for row in report["rows"]:
        if row["arm"] != "agent":
            continue
        k = row["task"]
        item = batch["records"][k]["audit"]
        a = item["arms"]["agent"]
        location = item["location"]
        choice = location["choice"]
        target = location["probes"][choice]["sites"]["A"] if choice is not None else None
        events = row["events"]
        messages = [e for e in events if e["origin"] == "model"]
        edits = [e for e in messages if e["round"]]
        refused = [dict(round=e["round"], error=e["error"]) for e in edits if not e["executed"]]
        attempts = iter(att for att in a["attempts"] if att["origin"] == "model")
        trials = []
        for change in edits:
            if not change["executed"]:
                continue
            trial_row = dict(round=change["round"], error=change["error"])
            if change["error"] != "incomplete_execution":
                attempt = next(attempts, None)
                require(attempt and attempt["patch"] == change["patch"], "wrong trial")
                # Positions refer to the public subset, one-based for the exported report.
                trial_row.update(
                    exceptions=sorted(
                        {v["value"][1] for v in attempt["events"] if v["value"][0] == "error"}
                    ),
                    failed=[i + 1 for i in attempt["failed"]],
                    regressed=[i + 1 for i in attempt["regressed"]],
                    functions=attempt["functions"],
                    patch=attempt["patch"],
                )
                if "edits" in attempt:
                    trial_row["sites"] = [
                        dict(at=x["at"], role=x["proof"]["role"], position=x["proof"]["position"])
                        for x in attempt["edits"]
                    ]
            trials.append(trial_row)
        require(
            not list(attempts) and len(trials) + len(refused) == len(edits), "missing edit outcome"
        )
        require(k not in result, "duplicate task")
        result[k] = dict(
            probes=len(location["probes"]),
            located=row["located"],
            selected={s: target[s] for s in ("path", "symbol", "start")} if target else None,
            public=row["public"],
            passed=row["passed"],
            origin=row["origin"],
            outcome=row["outcome"],
            refused=refused,
            model_trials=trials,
            **counts(events),
            input_tokens=sum(e["usage"]["prompt_tokens"] for e in messages),
            output_tokens=sum(e["usage"]["completion_tokens"] for e in messages),
            ms=sum(e["elapsed_ms"] for e in messages),
        )
    require(list(result) == list(batch["records"]), "missing task")
    for metric in (
        "diagnostics",
        "edits",
        "model_executions",
        "rule_executions",
        "input_tokens",
        "output_tokens",
        "ms",
    ):
        require(
            sum(v[metric] for v in result.values())
            == report["metrics"]["model_ms" if metric == "ms" else metric],
            "per-task count mismatch",
        )
    return result


def quality(rows):
    """A started sandbox, a clean return on every example and a correct result are distinct."""
    trials = [e for r in rows.values() for e in r["model_trials"]]
    edits = sum(r["edits"] for r in rows.values())
    incomplete = sum(e["error"] == "incomplete_execution" for e in trials)
    exceptional = sum(bool(e.get("exceptions")) for e in trials)
    clean = [k for k, r in rows.items() for e in r["model_trials"] if e.get("exceptions") == []]
    require(len(trials) == len(clean) + incomplete + exceptional, "unclassified execution")
    direct = {k: r for k, r in rows.items() if r["passed"] and r["origin"] == "model"}
    return dict(
        executed=len(trials),
        error_free=len(clean),
        exceptional=exceptional,
        incomplete=incomplete,
        error_free_tasks=sorted(set(clean)),
        error_free_pct=round(100 * len(clean) / edits, 2) if edits else None,
        no_execution=edits - len(trials),
        public_model_pass=sum(e["error"] is None for e in trials),
        first_edit=[k for k, r in direct.items() if r["edits"] == 1],
        after_static_only=[
            k for k, r in direct.items() if r["edits"] > 1 and len(r["model_trials"]) == 1
        ],
        after_runtime_failure=[k for k, r in direct.items() if len(r["model_trials"]) > 1],
    )


def comparison(old, plan, primary, report, search):
    trial.validate(plan, old)
    trial.seal(plan, primary, "primary")
    return paired_results(old, plan, primary, report, search, "primary")


def paired_results(old, plan, primary, report, search, name):
    """Both registered experiments share attribution but retain distinct seals and groups."""
    require(
        name in ("primary", "compact")
        and report["scope"] == primary["scope"] == name
        and report["seal"] == fingerprint(primary)
        and list(search) == list(primary["records"]) == [c["id"] for c in old.development["cases"]],
        "incorrect input",
    )
    before = cases(old.frozen, old.recount)
    after = cases(primary, report)
    rows = []
    for t in trial.base.tasks():
        k = t["id"]
        loc = primary["records"][k]["audit"]["location"]
        ranks = search[k]
        order = loc["search"]["order"]
        top = [order[i] for i in loc["search"]["top"]]
        target = ranks["target"]
        require(
            ranks["parent"] == t["parent"]
            and len(order) == ranks["size"]
            and ranks["retrieved"] == (order.index(target) + 1 if target in order else None)
            and ranks["reranked"] == (top.index(target) + 1 if target in top else None),
            "rank discrepancy",
        )
        for field in ("selected", "probes", "located"):
            same(before[k][field], after[k][field])
        ctrl = old.plan["controls"][k]
        rows.append(
            dict(
                task=k,
                repo=t["repo"],
                symbol=t["symbol"],
                search=ranks,
                public_rows=len(ctrl["public"]),
                independent_rows=len(ctrl["hidden"]),
                original_failures=[
                    j + 1
                    for j, i in enumerate(ctrl["public"])
                    if fingerprint(ctrl["before"][i]) != fingerprint(ctrl["after"][i])
                ],
                before=before[k],
                after=after[k],
            )
        )
    return dict(
        scope="fixed_development_only",
        group=name,
        registration=fingerprint(plan),
        old=trial.prior.BATCH,
        batch=fingerprint(primary),
        baseline=old.recount["metrics"],
        current=report["metrics"],
        paired=delta(old.recount["metrics"], report["metrics"]),
        runtime=dict(before=quality(before), after=quality(after)),
        by_task=rows,
    )
