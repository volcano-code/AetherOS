"""R4-25 independent scoring. The generation CLI never imports this module."""

from collections import Counter
from types import SimpleNamespace

from . import (
    model_gate,
    nineteen_pool as pool,
    study_protocol as protocol,
    study_score,
    thirteen_oracle as oracle,
    twenty,
)
from .admission import require
from .admit_runner import fingerprint
from .fourteen_score import same
from .seventeen_score import grade, located

EV = protocol.EV.parent / "r4-25"
RESERVE = "e5067e19f7d439fb219986219207c6c4e83ed7e07dae488091d9d316919f11ac"
REGISTRATION = "65ae8442dcb8ec6f6e2b720deb1d04f4fc1ddd2baa336d56fb000832b0b182d3"
DECISION = "8f498b1707bc5856a8e6e670c9ce87a3035b4a9bbae710cde0b950a648f9a252"

read = twenty.load


def check_registration(data, plan, reserve):
    decision = read(model_gate.EV / "decision.json")
    require(
        fingerprint(plan) == REGISTRATION
        and fingerprint(reserve) == RESERVE
        and fingerprint(decision) == DECISION
        and data["commitment"] == reserve["controls"]
        and plan["tasks"] == list(reserve["held_out"]),
        "blind registration drift",
    )
    model_gate.verify_prospective(plan, decision)
    protocol.validate(data, plan)


def registration():
    data = read(EV / "public.json")
    plan = read(EV / "plan.json")
    reserve = read(protocol.EV / "reserve.json")
    check_registration(data, plan, reserve)
    return data, plan, reserve


def check_partition(ticket, task, control):
    rows = control["rows"]
    before, after, mutated = (
        list(map(fingerprint, control[k])) for k in ("before", "after", "mutated")
    )
    n = len(rows)
    require(
        n >= 9
        and n == len(set(map(fingerprint, rows))) == len(before) == len(after) == len(mutated)
        and control["public"] == list(range(4))
        and control["hidden"] == list(range(4, n))
        and all(before[i] != after[i] for i in range(3))
        and before[3] == after[3]
        and before[4:] != after[4:]
        and any(before[i] == after[i] for i in range(4, n))
        and mutated[:4] == after[:4]
        and mutated[4:] != after[4:],
        "weak, overlapping or incomplete controls",
    )
    same(
        ticket,
        dict(
            parent=task["parent"],
            repo=task["repo"].split("/")[1],
            issue=control["issue"],
            adapter=control["driver"],
            inputs=rows[:4],
            actual=control["before"][:4],
            expected=control["after"][:4],
        ),
    )


def population(data, reserve, answer):
    tasks, native, controls = (answer[k] for k in ("tasks", "native", "controls"))
    require(
        fingerprint(answer) == reserve["controls"] == data["commitment"]
        and answer["base"] == reserve["baseline"]
        and answer["sources"] == reserve["sources"]
        and list(tasks) == list(controls) == list(data["tickets"])
        and reserve["native"] == {k: fingerprint(v) for k, v in native.items()}
        and reserve["held_out"] == {k: fingerprint([v, controls[k]]) for k, v in tasks.items()},
        "unmatched answer archive",
    )
    seen = pool.Exclusions()
    for name, group in (("tasks", tasks), ("native", native)):
        same(dict(Counter(t["repo"] for t in group.values())), reserve["distribution"][name])
        for key, task in group.items():
            require(task["id"] == key and not seen.overlaps(task), "duplicate repair")
            seen.remember(task)
    for key, ctrl in controls.items():
        check_partition(data["tickets"][key], tasks[key], ctrl)
    same(
        reserve["admission"],
        dict(
            runs=2,
            public=sum(len(c["public"]) for c in controls.values()),
            independent=sum(len(c["hidden"]) for c in controls.values()),
            overbroad_rejected=len(tasks),
        ),
    )


def open_seal():
    data, plan, reserve = registration()
    batch = read(EV / "frozen.json")
    protocol.validate_seal(data, plan, batch)
    answer = read(EV / "controls.json")
    population(data, reserve, answer)
    return data, plan, batch, answer


def check_history(answer, roots, execute=False):
    """Check local Git ancestry and source digests, optionally rerun all three controls."""
    for key, t in (answer["tasks"] | answer["native"]).items():
        root = roots[t["repo"].split("/")[1]]
        fixed = t["fixed"]
        parent = pool.git(root, "log", "-1", "--format=%P", fixed).decode().strip()
        require(parent == t["parent"], "parent changed")
        pool.git(root, "merge-base", "--is-ancestor", fixed, answer["sources"][t["repo"]])
        if key in answer["native"]:
            continue
        ctrl = answer["controls"][key]
        versions = [oracle.function(root, t, b) for b in (False, True)]
        same([src for _, src in versions], ctrl["src"])
        if execute:
            before, after = (text for text, _ in versions)
            old, new = ctrl["mutant"]
            require(after.count(old) == 1, "ambiguous negative control")
            mutant = after.replace(old, new, 1)
            driver = ctrl["driver"].replace("ENTRY", t["symbol"])
            for name, text in (("before", before), ("after", after), ("mutated", mutant)):
                same(oracle.observe(text, driver, ctrl["rows"]), ctrl[name])
            print(key, "calibrated", flush=True)


def verify(data, plan, batch, answer, report):
    # Use the original grader's recorded-observation branch. A placeholder
    # denotes a submitted program. No source text is interpreted here.
    check_registration(data, plan, read(protocol.EV / "reserve.json"))
    protocol.validate_seal(data, plan, batch)
    population(data, read(protocol.EV / "reserve.json"), answer)
    results = {}
    cohort = _cases(answer)
    for k, task in answer["tasks"].items():
        audit = batch["records"][k]["audit"]
        programs = {}
        for name, arm in audit["arms"].items():
            location = audit["pure_location" if name == "pure" else "location"]
            submitted = arm["status"] == "public_pass" and located(task, location)
            programs[name] = True if submitted else None
        results[k] = grade(
            task, answer["controls"][k], audit, programs, report["grades"][k], cohort=cohort
        )
    same(report, study_score.summarize(data, plan, batch, results))
    return fingerprint(report)


def _cases(answer):
    return SimpleNamespace(
        CASES={
            k: SimpleNamespace(driver=c["driver"], rows=c["rows"])
            for k, c in answer["controls"].items()
        }
    )


async def score(data, plan, batch, answer, roots, recorded=None, *, execute=False, cache=None):
    # Verify the complete public transcript, including every prompt and edit,
    # before submitting even the first surviving program to the held-out runner.
    programs = {
        k: v
        async for k, v in protocol.replay(data, plan, batch, roots, execute=execute, cache=cache)
    }
    check_history(answer, roots)
    results = {}
    cohort = _cases(answer)
    for k, task in answer["tasks"].items():
        print(k, "grading", flush=True)
        results[k] = grade(
            task,
            answer["controls"][k],
            batch["records"][k]["audit"],
            programs[k],
            None if recorded is None else recorded["grades"][k],
            cohort=cohort,
        )
    result = study_score.summarize(data, plan, batch, results)
    verify(data, plan, batch, answer, result)
    if recorded is not None:
        same(result, recorded)
    return result
