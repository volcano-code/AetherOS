"""Recount the immutable R4-18 experiment. No new generation, grading or task selection."""

import ast
from collections import Counter

from aetheros.workbench.decision_events import counts, events

from . import eighteen as baseline
from .admission import require
from .admit_runner import fingerprint
from .seventeen_score import located

# Canonical values from the published commit, independent of incoming self-reported seals.
BASE = "334c721c42c5122c4eeeb4117cf9bfdd00c33ce5"
PLAN = "b0a55a51e807b4577829d9e7ea144d0af16cf6c4ae9730a8bea6221a0f9546d6"
BATCH = "326303a605deb48c0b9a8ec5f9e45c22a5b21e2e11a82a82b05872976e3ec3f6"
REPORT = "fa648e32b492f49915ea3aaa168ff6acbeadc6513190cd34a2a0191c2292380c"
ARMS = ("pure", "rules", "agent")


def development(plan):
    require(fingerprint(plan) == PLAN, "changed R4-18 controls")
    baseline.validate(plan)
    cases = []
    for t in baseline.tasks():
        k = t["id"]
        case, c = baseline.CASES[k], plan["controls"][k]
        row = dict(
            id=k,
            repo=t["repo"],
            parent=t["parent"],
            fixed=t["fixed"],
            task_sha256=fingerprint(t),
            issue_sha256=fingerprint(case.issue),
            adapter_sha256=fingerprint(case.driver),
        )
        for part in ("public", "hidden"):
            samples = [[i, case.rows[i], c["before"][i], c["after"][i]] for i in c[part]]
            row[part + "_count"] = len(samples)
            row[part + "_sha256"] = fingerprint(samples)
        cases.append(row)
    return dict(
        role="development_only",
        source=BASE,
        plan=PLAN,
        batch=BATCH,
        report=REPORT,
        cases=cases,
        cases_sha256=fingerprint(cases),
    )


def summarize(rows):
    result = {}
    for key, field in (
        ("independent", "passed"),
        ("public", "public"),
        ("executions", "executions"),
        ("located", "located"),
    ):
        result[key] = {a: sum(r[field] for r in rows if r["arm"] == a) for a in ARMS}
    agent = [r for r in rows if r["arm"] == "agent"]
    items = [e for r in agent for e in r["events"]]
    turns = [e for e in items if e["origin"] == "model"]
    require(len({e["receipt"] for e in turns}) == len(turns), "reused receipt")
    result.update(counts(items))
    result.update(
        tasks=len(agent),
        calls=len(turns),
        tokens=sum(e["usage"]["total_tokens"] for e in turns),
        input_tokens=sum(e["usage"]["prompt_tokens"] for e in turns),
        output_tokens=sum(e["usage"]["completion_tokens"] for e in turns),
        model_ms=sum(e["elapsed_ms"] for e in turns),
        before_execution=result["edits"] - result["model_executions"],
        edit_errors=dict(Counter(e["error"] for e in turns if e["round"] and e["error"])),
        delta_pp=round(
            100 * (result["independent"]["agent"] - result["independent"]["rules"]) / len(agent), 2
        ),
    )
    executed, failed, direct, fallback = [], [], [], []
    for r in agent:
        trials = [e for e in r["events"] if e["executed"] and e["origin"] == "model"]
        if trials:
            executed.append(r["task"])
        if any(e["error"] == "wrong_result" for e in trials):
            failed.append(r["task"])
        if r["passed"]:
            (direct if r["origin"] == "model" else fallback).append(r["task"])
    result.update(
        model_tasks=executed,
        failed_execution_tasks=failed,
        direct=direct,
        fallback=fallback,
        recovered=sorted(set(failed) & set(direct)),
    )
    return result


def recount(plan, frozen, report):
    require(fingerprint(plan) == frozen["plan"] == PLAN, "unrecognized plan")
    require(fingerprint(frozen) == report["seal"] == BATCH, "unrecognized batch")
    require(fingerprint(report) == REPORT, "unrecognized grades")
    baseline.validate(plan)
    rows = []
    for t in baseline.tasks():
        k = t["id"]
        audit = frozen["records"][k]["audit"]
        ctrl = plan["controls"][k]
        held_out = [ctrl["after"][i] for i in ctrl["hidden"]]
        for arm in ARMS:
            location = audit["pure_location" if arm == "pure" else "location"]
            correct = located(t, location)
            a = audit["arms"][arm]
            g = report["grades"][k]["arms"][arm]
            ok = a["status"] == "public_pass"
            passed = correct and ok and fingerprint(g["observations"]) == fingerprint(held_out)
            origin = a["attempts"][a["selected"]]["origin"] if ok and correct else None
            require((g["status"] == "passed") == passed and g["origin"] == origin, "grade drift")
            rows.append(
                dict(
                    task=k,
                    arm=arm,
                    located=correct,
                    public=ok,
                    outcome=g["status"],
                    passed=passed,
                    origin=origin,
                    executions=a.get("runs", 0),
                    events=events(a),
                )
            )
    metrics = summarize(rows)
    published = report["summary"]
    for name in ("tasks", "calls", "tokens", "model_ms", "direct", "fallback", "delta_pp"):
        require(metrics[name] == published[name], "recount mismatch " + name)
    for arm in ARMS:
        for key, col in (("independent", "passed"), ("public", "public"), ("executions", "trials")):
            require(metrics[key][arm] == published["coverage"][arm][col], "arm totals")
    return dict(source=BASE, batch=BATCH, metrics=metrics, rows=rows)


def check(dev, record, plan, frozen, report):
    require(fingerprint(dev) == fingerprint(development(plan)), "development drift")
    require(fingerprint(record) == fingerprint(recount(plan, frozen, report)), "metrics drift")
    return _breakdown(dev, record, plan["strategy"]["rounds"], report["summary"])


def _breakdown(dev, record, rounds, published):
    """Derive paired outcomes and correction opportunities only after verifying the ledger."""
    index = {(r["task"], r["arm"]): r for r in record["rows"]}
    paired = dict(agent_only=[], rules_only=[], both=[], neither=[])
    repos, with_globals = {}, []
    retry = dict(
        failed=[],
        remaining_edits={},
        executed_another_model_patch=[],
        model_recovered=[],
        rule_recovered=[],
    )
    for case in dev["cases"]:
        k = case["id"]
        driver = baseline.CASES[k].driver
        if any(isinstance(n, ast.Global) for n in ast.walk(ast.parse(driver))):
            with_globals.append(k)
        totals = repos.setdefault(case["repo"], dict(tasks=0, pure=0, rules=0, agent=0))
        totals["tasks"] += 1
        for arm in ARMS:
            totals[arm] += index[k, arm]["passed"]
        agent = index[k, "agent"]
        rules = index[k, "rules"]
        if agent["passed"] == rules["passed"]:
            group = "both" if agent["passed"] else "neither"
        else:
            group = "agent_only" if agent["passed"] else "rules_only"
        paired[group].append(k)
        trials = [e for e in agent["events"] if e["origin"] == "model" and e["executed"]]
        if not trials or trials[0]["error"] != "wrong_result":
            continue
        retry["failed"].append(k)
        remaining = rounds - trials[0]["round"]
        if remaining:
            retry["remaining_edits"][k] = remaining
        if len(trials) > 1:
            retry["executed_another_model_patch"].append(k)
        if agent["passed"]:
            key = "model_recovered" if agent["origin"] == "model" else "rule_recovered"
            retry[key].append(k)
    require(all(paired[k] == published[k] for k in paired), "paired outcome mismatch")
    require(retry["model_recovered"] == published["recovered_after_execution"], "recovery mismatch")
    m = record["metrics"]
    return dict(
        controlled_drivers=len(dev["cases"]),
        drivers_with_globals=with_globals,
        paired=paired,
        by_repository=repos,
        edit_execution_percent=round(100 * m["model_executions"] / m["edits"], 2),
        after_first_failed_execution=retry,
    )


def check_smoke(job):
    """Check the separate two-file synthetic smoke receipt, never counted as a real defect."""
    from aetheros.workbench.grounded_revision import VERSION

    require(
        job["statement"] and job["policy"] == VERSION and job["status"] == "passed",
        "wrong smoke policy",
    )
    (attempt,) = job["attempts"]
    d = attempt["summary"]["decision"]
    require(
        d["policy"] == VERSION
        and d["origin"] == "model"
        and d["status"] == "public_pass"
        and d["patch"] == fingerprint(attempt["diff"])
        and d["alias_grounded"]
        and d["counts"] == dict(diagnostics=1, edits=1, model_executions=1, rule_executions=0)
        and len(d["prompts"]) == 2
        and not d["errors"]
        and attempt["tokens"] > 0,
        "invalid smoke attribution",
    )
    before, after = attempt["before"], attempt["after"]
    require(
        before["suite"] == after["suite"]
        and before["run"] != after["run"]
        and before["backend"] == after["backend"]
        and before["image"] == after["image"]
        and before["total"] == after["total"] == before["failed"] == 2
        and before["skipped"] == after["skipped"] == after["failed"] == 0
        and set(after["modules"]) == {"orders.py", "fees.py"},
        "unverified smoke tests",
    )


def check_replay(replay, record):
    from aetheros.workbench.grounded_revision import VERSION

    data = replay["decisions"]
    require(
        replay["scope"] == "development_replay"
        and replay["batch"] == record["batch"] == BATCH
        and list(data) == list(baseline.CASES),
        "incomplete replay",
    )
    for row in record["rows"]:
        if row["arm"] != "agent":
            continue
        d = data[row["task"]]
        items = row["events"]
        picked = items[-1] if row["public"] else {}
        require(
            d["policy"] == VERSION
            and fingerprint(d["counts"]) == fingerprint(counts(items))
            and len(d["prompts"]) == sum(e["origin"] == "model" for e in items)
            and d["errors"] == [e["error"] for e in items if e["origin"] == "model" and e["error"]]
            and d["patch"] == picked.get("patch")
            and d["origin"] == picked.get("origin")
            and (d["status"] == "public_pass") == row["public"],
            "changed public decision " + row["task"],
        )
