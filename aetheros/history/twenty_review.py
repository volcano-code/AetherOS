"""Reconcile the published paired experiments. No inference and no pooling across groups."""

from collections import Counter
from . import compact_trial, guided_trial, twenty, twenty_audit, twenty_score
from .admission import require
from .admit_runner import fingerprint
from .fourteen_score import same
from .snapshot import digest


def funnel(comparison, side):
    """Partition each request once. Only the 33 public inputs, all expecting values, are used here."""
    require(side in ("before", "after"), "invalid comparison side")
    metrics = comparison["baseline" if side == "before" else "current"]
    rows = {c["task"]: c[side] for c in comparison["by_task"]}
    require(list(rows) == list(twenty.base.CASES), "changed task order")
    edits = dict(
        requested=0, not_executed=0, incomplete=0, exceptional=0, wrong_value=0, public_pass=0
    )
    reasons = Counter()
    successful = []
    clean = set()
    incomplete = []
    for k, row in rows.items():
        trials, refused = row["model_trials"], row["refused"]
        require(
            sorted(e["round"] for e in trials + refused) == list(range(1, row["edits"] + 1))
            and len(trials) == row["model_executions"],
            "missing or duplicated edit outcome",
        )
        edits["requested"] += row["edits"]
        edits["not_executed"] += len(refused)
        reasons.update(r["error"] for r in refused)
        for t in trials:
            if t["error"] == "incomplete_execution":
                edits["incomplete"] += 1
                incomplete.append(k)
            elif t["exceptions"]:
                require(t["error"] == "wrong_result" and t["failed"], "unclassified exception")
                edits["exceptional"] += 1
            else:
                clean.add(k)
                if t["failed"]:
                    require(t["error"] == "wrong_result", "unclassified value mismatch")
                    edits["wrong_value"] += 1
                else:
                    require(
                        t["error"] is None and row["public"] and t["round"] == row["edits"],
                        "unpaired public pass",
                    )
                    successful.append(k)
                    edits["public_pass"] += 1
    require(
        edits["requested"] == metrics["edits"]
        and edits["requested"] - edits["not_executed"] == metrics["model_executions"]
        and sum(n for key, n in edits.items() if key != "requested") == edits["requested"]
        and set(metrics["direct"]) <= set(successful) <= clean
        and len(successful) == len(set(successful)),
        "edit outcome drift",
    )
    if "not_executed" in metrics:
        same(dict(reasons), metrics["not_executed"])
    tasks = dict(
        model_executed=sum(bool(r["model_trials"]) for r in rows.values()),
        model_clean=len(clean),
        model_public=len(successful),
        system_public=sum(r["public"] for r in rows.values()),
        model_independent=len(metrics["direct"]),
        rule_independent=len(metrics["fallback"]),
        system_independent=sum(r["passed"] for r in rows.values()),
    )
    require(
        tasks["model_executed"] == len(metrics["model_tasks"])
        and tasks["system_public"] == metrics["public"]["agent"]
        and tasks["system_independent"] == metrics["independent"]["agent"],
        "task outcome drift",
    )
    return dict(
        edits=edits,
        tasks=tasks,
        not_executed=dict(reasons),
        without_model=[k for k, r in rows.items() if not r["diagnostics"]],
        incomplete=sorted(set(incomplete)),
    )


def followups(rows):
    """Separate another model request, another execution and a repaired task."""
    result = dict(
        retried_after_execution=[],
        executed_again=[],
        model_recovered_after_rejection=[],
        model_recovered_after_execution=[],
        rule_after_failed_execution=[],
    )
    for k, r in rows.items():
        trials = r["model_trials"]
        if not trials:
            continue
        first = trials[0]
        direct = r["passed"] and r["origin"] == "model"
        if first["error"] == "wrong_result":
            if first["round"] < r["edits"]:
                result["retried_after_execution"].append(k)
            if len(trials) > 1:
                result["executed_again"].append(k)
            if direct:
                result["model_recovered_after_execution"].append(k)
            elif r["passed"]:
                result["rule_after_failed_execution"].append(k)
        elif first["error"] is None and direct and first["round"] > 1:
            result["model_recovered_after_rejection"].append(k)
    return result


def attribution(old, report, comparison):
    require(
        report["scope"] == comparison["group"] in PAIRED and report["seal"] == comparison["batch"],
        "unpaired review",
    )
    tasks = twenty.base.tasks()
    cases = comparison["by_task"]
    require(
        [r["task"] for r in cases] == list(report["grades"]) == [t["id"] for t in tasks],
        "cohort drift",
    )
    same(comparison["current"], report["metrics"])
    selected = {}
    mismatches = {}
    by_repo = {}
    rows = {}
    for t, c in zip(tasks, cases, strict=True):
        k = t["id"]
        row = rows[k] = c["after"]
        g = report["grades"][k]
        grade = g["arms"]["agent"]
        ctrl = old.plan["controls"][k]
        n = len(ctrl["hidden"])
        qualified = row["located"] and row["public"]
        observed = grade["observations"]
        require(
            g["hidden"] == n == c["independent_rows"]
            and row["located"] == g["located"]
            and bool(row["origin"]) == qualified
            and row["origin"] == grade["origin"]
            and row["outcome"] == grade["status"]
            and len(observed) == (n if qualified else 0),
            "independent coverage drift",
        )
        if qualified:
            selected[k] = n
            count = sum(
                fingerprint(v) != fingerprint(ctrl["after"][i])
                for v, i in zip(observed, ctrl["hidden"], strict=True)
            )
            if count:
                mismatches[k] = count
            require(
                row["outcome"] == ("hidden_failed" if count else "passed"),
                "independent result drift",
            )
        require(row["passed"] == (qualified and k not in mismatches), "independent pass drift")
        require(t["repo"] == c["repo"], "repository drift")
        group = by_repo.setdefault(
            t["repo"], dict(tasks=0, located=0, executed=0, public=0, passed=0, direct=0, rules=0)
        )
        group["tasks"] += 1
        for name in ("located", "public", "passed"):
            group[name] += row[name]
        group["executed"] += bool(row["model_executions"])
        group["direct"] += row["passed"] and row["origin"] == "model"
        group["rules"] += g["arms"]["rules"]["status"] == "passed"
    correct = {k: r for k, r in rows.items() if r["located"]}
    clean = twenty_audit.quality(correct)
    require(
        sum(row["passed"] for row in rows.values()) == report["metrics"]["independent"]["agent"],
        "independent total drift",
    )
    return dict(
        checked_tasks=list(selected),
        checked_inputs=sum(selected.values()),
        independent_mismatches=mismatches,
        by_repo=by_repo,
        feedback=followups(rows),
        located_only=dict(
            tasks=len(correct),
            edits=sum(r["edits"] for r in correct.values()),
            executions=clean["executed"],
            clean=clean["error_free"],
            passed=sum(r["passed"] for r in correct.values()),
            refused=dict(Counter(e["error"] for r in correct.values() for e in r["refused"])),
        ),
    )


# The manifest binds the exact public inputs as well as the derived tables.
# An edited report and its new self-reported fingerprint cannot validate each other.
MANIFEST = "ec3d6fb3ad15a02e199966caeead7bba85c45b9009d0275113348fc9f3ce7140"
SUPPLEMENTS = {"compact": compact_trial, "guided": guided_trial}
GROUPS = ("primary", "diagnostic", *SUPPLEMENTS)
PAIRED = ("primary", *SUPPLEMENTS)
FILES = (
    "plan.json",
    "protocol.md",
    "comparison.json",
    *(f"{g}/{n}" for g in SUPPLEMENTS for n in ("plan.json", "protocol.md", "comparison.json")),
    "regression.json",
    "review.json",
    "report.html",
    *(f"{g}/{name}.json" for g in GROUPS for name in ("frozen", "report")),
    *(f"{g}/{name}.json" for g in PAIRED for name in ("workbench", "evaluation")),
)


def manifest(folder):
    return {name: digest((folder / name).read_bytes()) for name in FILES}


def check_files(folder):
    data = twenty.load(folder / "manifest.json")
    require(fingerprint(data) == MANIFEST and set(data) == set(FILES), "changed R4-20 manifest")
    for name, value in manifest(folder).items():
        require(value == data[name], "changed R4-20 artifact " + name)


def derived(old, folder, smoke, search=None):
    """Recompute the comparisons from the primary evidence, even on a model-free checkout."""
    plan = twenty.load(folder / "plan.json")
    twenty.validate(plan, old)
    plans = {g: twenty.load(folder / g / "plan.json") for g in SUPPLEMENTS}
    for g, driver in SUPPLEMENTS.items():
        driver.validate(old, plans[g])
    comparisons = {}
    groups = {}
    seen = set()
    for group in GROUPS:
        root = folder / group
        batch = twenty.load(root / "frozen.json")
        report = twenty.load(root / "report.json")
        rows = [
            e
            for r in report["rows"]
            if r["arm"] == "agent"
            for e in r["events"]
            if e["origin"] == "model"
        ]
        receipts = {r["receipt"] for r in rows}
        require(len(receipts) == len(rows) and not seen & receipts, "reused model receipts")
        seen.update(receipts)
        if group not in SUPPLEMENTS:
            same(report, twenty_score.summarize(old, plan, batch, report["grades"], group))
        if group == "diagnostic":
            groups[group] = dict(
                scope="given_location_only",
                tasks=plan["diagnostic"],
                qualified_for_paired_credit=False,
                metrics=report["metrics"],
            )
            continue
        comparison = twenty.load((root if group in SUPPLEMENTS else folder) / "comparison.json")
        if search is None:
            search = {v["task"]: v["search"] for v in comparison["by_task"]}
        renderer = SUPPLEMENTS.get(group, twenty_audit)
        same(
            comparison,
            renderer.comparison(old, plans.get(group, plan), batch, report, search),
        )
        comparisons[group] = comparison
        groups[group] = attribution(old, report, comparison)
        groups[group]["paired_with_rules"] = report["paired"]
        groups[group]["coverage"] = dict(
            tasks=len(report["grades"]),
            model=len(report["metrics"]["model_tasks"]),
            public=report["metrics"]["public"]["agent"],
            passed=report["metrics"]["independent"]["agent"],
        )
        groups[group]["smoke"] = smoke(root, group == "compact", guided=group == "guided")
    counts = {"baseline": funnel(comparisons["primary"], "before")}
    for group, comparison in comparisons.items():
        same(counts["baseline"], funnel(comparison, "before"))
        counts[group] = funnel(comparison, "after")
    compact_decision = compact_trial.decision(
        old.recount["metrics"],
        comparisons["primary"],
        comparisons["compact"],
        groups["compact"]["smoke"]["passed"],
    )
    decision = guided_trial.decision(
        old.recount["metrics"],
        comparisons["primary"],
        comparisons["compact"],
        comparisons["guided"],
        groups["guided"]["smoke"]["passed"],
    )
    preferred = "compact" if compact_decision["promote"] else "expression"
    return dict(
        scope="fixed_development_only",
        groups=groups,
        funnel=counts,
        compact_decision=compact_decision,
        decision=decision,
        preferred_policy="guided" if decision["promote"] else preferred,
    )
