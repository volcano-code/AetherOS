"""Post-seal checks against the actual changed tests, with no model or fix in the loop."""

import ast
from dataclasses import replace
import json

from aetheros.workbench import native_partition, native_snapshot, native_tests, reliable_edit
from aetheros.workbench.local_repository import Repository
from . import reliable_study as study, reliable_score as score
from .admission import require
from .admit_runner import fingerprint
from .fourteen_score import same

EV = study.EV / "blind"
PROTOCOL = study.EV / "native-protocol.md"
NOT_RUN = native_tests.PROBLEMS | {
    "no_tests",
    "inconclusive",
    "timed_out",
    "output_limit",
    "runner_failed",
    "invalid_receipt",
}


def _methods(path, raw):
    tree = ast.parse(raw)
    tests = {}
    for owner in [tree, *(node for node in tree.body if isinstance(node, ast.ClassDef))]:
        prefix = path if owner is tree else path + "::" + owner.name
        for fn in owner.body:
            if not isinstance(
                fn, (ast.FunctionDef, ast.AsyncFunctionDef)
            ) or not fn.name.startswith("test"):
                continue
            name = prefix + "::" + fn.name
            require(native_partition.METHOD.fullmatch(name) and name not in tests, "ambiguous test")
            tests[name] = ast.dump(fn)
    return tests


def changed(parent, reference):
    """Keep decorators, parameter sets and test bodies. Ignore whitespace and relocated lines."""
    selected = []
    for path, raw in sorted(reference.items()):
        old = parent.get(path, b"")
        if old == raw or not native_snapshot.TEST.fullmatch(path):
            continue
        previous = _methods(path, old)
        selected.extend(
            name for name, tree in _methods(path, raw).items() if previous.get(name) != tree
        )
    return selected


def modules(repo, location, name, arm):
    """Recover only the selected edit. Verify both the file diff and the executed program."""
    hit = location["probes"][location["choice"]]
    sites = hit["sites"]
    sources = study.atomic_edit.sources(repo, sites)
    row = arm["attempts"][-1]
    require(row["status"] == "public_pass" and row["executed"], "no submission")
    raw = row["turn"]["response"].strip()
    if name == "baseline":
        changes = study.atomic_agent.normalize(sources, json.loads(raw)["edits"])
        code, files, diff = study.atomic_edit.render(repo, sites, changes)
    else:
        require(name in ("reliable", "scoped"), "unknown arm")
        fenced = reliable_edit.FENCE.fullmatch(raw)
        answers = json.loads(fenced[2] if fenced else raw)
        result = reliable_edit.build(repo, sites, sources, answers[row["selected"]])
        code, files, diff = result["code"], result["modules"], result["diff"]
    same(fingerprint(diff), row["patch"])
    program = study.execution_context.bundle(repo, hit, code)
    same(study.digest(program.encode()), arm["program"])
    return files


def verdict(groups, arm):
    if not groups:
        return "no_changed_tests"
    reproduced = False
    failed = False
    for results in groups.values():
        parent, reference, candidate = (results[k] for k in ("parent", "reference", arm))
        for run in (parent, reference, candidate):
            if run["status"] != "completed":
                require(run["status"] in NOT_RUN, "unsupported test status")
                return run["status"]
        for field in ("suite", "environment", "pytest", "total", "image", "backend"):
            if len({r[field] for r in (parent, reference, candidate)}) != 1:
                return "inconclusive"
        if reference["failed"]:
            return "reference_failed"
        if parent["failed"]:
            reproduced = True
        if candidate["failed"]:
            failed = True
    if not reproduced:
        return "unreproduced"
    return "failed" if failed else "passed"


def _probe(plan, sources):
    result = native_tests.run(plan, sources)
    require(
        result.get("cleaned") is True and result.get("exited") is True,
        "unconfirmed native test cleanup",
    )
    # Retain stable file, environment, suite and outcome hashes for exact replay.
    return {k: v for k, v in result.items() if k not in ("run", "duration_ms", "cleaned", "exited")}


def suites(root, task, entry):
    specs = [str(root) + "::" + task[key] for key in ("parent", "fixed")]
    parent, ref = map(Repository.open, specs)
    registry = native_snapshot.Registry({parent.key: specs[0], ref.key: specs[1]}, [parent, ref])
    try:
        selectors = changed(parent.files, ref.files)
        plans = {}
        for target in selectors:
            file = target.partition("::")[0]
            plan = registry.compare(parent.key, ref.key, file)
            plans[target] = replace(plan, description=dict(plan.description, suite=target))
    except (SyntaxError, ValueError, RecursionError):
        return dict(problem="unsupported_snapshot", groups={})
    patches = {
        name: modules(parent, entry["location"], name, arm)
        for name, arm in entry["arms"].items()
        if arm["program"]
    }
    groups = {}
    for target, plan in plans.items():
        require(
            all(m and m.keys() <= plan.parent.keys() for m in patches.values()), "non-source edit"
        )
        versions = dict(parent=plan.parent, reference=plan.reference)
        versions.update({name: plan.parent | m for name, m in patches.items()})
        groups[target] = {name: _probe(plan, files) for name, files in versions.items()}
    return dict(problem=None, groups=groups)


def recount(batch, results, *, arms=tuple(study.ARMS)):
    claimed = {
        key: [name for name, r in entry["arms"].items() if r["program"]]
        for key, entry in batch["records"].items()
    }
    same(list(results), [k for k, names in claimed.items() if names])
    tasks = {}
    for key, names in claimed.items():
        require(set(names) <= set(arms), "unexpected submitted arm")
        out = {arm: "no_submission" for arm in arms}
        if names:
            groups = results[key]["groups"]
            problem = results[key]["problem"]
            require(
                problem is None or (problem == "unsupported_snapshot" and not groups),
                "wrong exclusion",
            )
            for target, values in groups.items():
                require(
                    native_partition.METHOD.fullmatch(target)
                    and set(values) == {"parent", "reference", *names},
                    "unmatched selector",
                )
                for result in values.values():
                    require(
                        result["status"] in NOT_RUN | {"completed"}
                        and result["image"] == native_tests.PYTEST_IMAGE,
                        "unexpected native receipt",
                    )
                    if result["status"] == "completed":
                        require(
                            all(type(result[k]) is int for k in ("total", "failed", "skipped"))
                            and result["skipped"] == 0
                            and 0 <= result["failed"] <= result["total"]
                            and result["total"] > 0,
                            "incomplete native result",
                        )
            if groups:
                for name in ["parent", "reference", *names]:
                    require(
                        len({runs[name]["source"] for runs in groups.values()}) == 1,
                        "changed source between tests",
                    )
            for name in names:
                out[name] = problem or verdict(groups, name)
        tasks[key] = out
    return dict(
        batch=fingerprint(batch),
        protocol=study.digest(PROTOCOL.read_bytes()),
        results=results,
        tasks=tasks,
        totals={
            name: dict(
                submitted=sum(name in x for x in claimed.values()),
                passed=sum(t[name] == "passed" for t in tasks.values()),
                tasks=len(tasks),
            )
            for name in arms
        },
    )


def check_main():
    read = study.read
    data, plan, batch, answer, report = (
        read(EV / (k + ".json")) for k in ("public", "plan", "frozen", "controls", "report")
    )
    same(score.summarize(data, plan, batch, answer, report["observations"]), report)
    return data, plan, batch, answer, report


async def run(roots):
    data, plan, batch, answer, _ = check_main()
    await score.replay(data, plan, batch, roots)
    score.history(answer, roots)
    results = {}
    for key, entry in batch["records"].items():
        if not any(r["program"] for r in entry["arms"].values()):
            continue
        task = answer["tasks"][key]
        print(key, "checking changed tests", flush=True)
        results[key] = suites(roots[data["tickets"][key]["repo"]], task, entry)
        print(key, "groups", len(results[key]["groups"]), flush=True)
    return recount(batch, results)


def dashboard(report, native, *, arms=tuple(study.ARMS)):
    """Only the aggregate counters and per-task outcomes needed by the workbench."""
    summary = {}
    for name in arms:
        stats = report["totals"][name]
        summary[name] = {
            key: stats[key]
            for key in (
                "tasks",
                "requests",
                "executions",
                "coverage",
                "public",
                "independent",
                "executed_after_rejection",
                "corrected_after_execution",
                "tokens",
                "model_ms",
            )
        }
        summary[name]["upstream"] = native["totals"][name]["passed"]
    rows = []
    for key, task in report["tasks"].items():
        details = {}
        for name in arms:
            arm = task["arms"][name]
            details[name] = dict(
                status=arm["status"],
                requests=arm["requests"],
                executions=arm["executions"],
                errors=arm["errors"],
                upstream=native["tasks"][key][name],
            )
        rows.append(
            dict(id=key, repo=task["repo"].partition("/")[2], symbol=task["target"], arms=details)
        )
    return dict(summary=summary, rows=rows, located=report["correct_locations"])


def collect():
    _, _, batch, _, report = check_main()
    saved = study.read(EV / "native.json")
    actual = recount(batch, saved["results"])
    same(actual, saved)
    return dashboard(report, actual)
