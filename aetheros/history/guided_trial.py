"""Final development comparison. Only the public edit prompt differs from R4-20.1."""

import importlib.util

from aetheros.workbench import guided_agent
from . import compact_trial, twenty, twenty_audit
from .admission import require
from .admit_runner import fingerprint
from .fourteen_score import same

SCOPE = "guided"
EV = twenty.EV / SCOPE


def register(old):
    parent = twenty.load(compact_trial.EV / "plan.json")
    compact_trial.validate(old, parent)
    return dict(_driver.register(old), compact_plan=fingerprint(parent))


def validate(old, plan):
    require(fingerprint(plan) == fingerprint(register(old)), "guided registration drift")


def prerequisites(folder, old):
    compact_trial.prerequisites(folder, old)
    plan = twenty.load(compact_trial.EV / "plan.json")
    batch = twenty.load(folder / "compact" / "frozen.json")
    report = twenty.load(folder / "compact" / "report.json")
    same(report, compact_trial.summarize(old, plan, batch, report["grades"]))


def _instance():
    # The previous experiment pins its driver bytes. Share the exact inference, receipt,
    # replay and grading implementations in an isolated instance without changing it.
    spec = importlib.util.spec_from_file_location(
        __package__ + "._guided_trial", compact_trial.__file__
    )
    driver = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(driver)
    driver.SCOPE, driver.EV = SCOPE, EV
    driver.SOURCES = (*compact_trial.SOURCES, "history/guided_trial", "workbench/guided_agent")
    driver.compact_agent = guided_agent
    driver.validate = validate
    driver.prerequisites = prerequisites
    return driver


_driver = _instance()
run = _driver.run
seal = _driver.seal
summarize = _driver.summarize
score = _driver.score
check_record = _driver.check_record


def comparison(old, plan, batch, report, search):
    same(report, summarize(old, plan, batch, report["grades"]))
    # The frozen primary comparison validates the fixed cohort, target ranks and baseline.
    # Only its metadata and "before" columns may be reused. No primary outcomes are selected.
    main = twenty_audit.comparison(
        old,
        twenty.load(twenty.EV / "plan.json"),
        twenty.load(twenty.EV / "primary" / "frozen.json"),
        twenty.load(twenty.EV / "primary" / "report.json"),
        search,
    )
    after = twenty_audit.cases(batch, report)
    rows = []
    for entry in main["by_task"]:
        k = entry["task"]
        row = after[k]
        for field in ("selected", "probes", "located"):
            same(entry["before"][field], row[field])
        rows.append(dict(entry, after=row))
    return dict(
        scope=main["scope"],
        group=SCOPE,
        registration=fingerprint(plan),
        old=main["old"],
        batch=fingerprint(batch),
        baseline=main["baseline"],
        current=report["metrics"],
        paired=twenty_audit.delta(main["baseline"], report["metrics"]),
        runtime=dict(before=main["runtime"]["before"], after=twenty_audit.quality(after)),
        by_task=rows,
    )


def decision(old, primary, compact, guided, smoke):
    result = compact_trial.decision(old, primary, guided, smoke)
    paired = twenty_audit.delta(compact["current"], guided["current"])
    clean = compact["runtime"]["after"]["error_free"]
    current = guided["runtime"]["after"]["error_free"]
    require(
        type(clean) is int and 0 <= clean <= compact["current"]["model_executions"],
        "invalid control",
    )
    gates = dict(
        result["gates"],
        retained_compact=not paired["losses"],
        at_least_compact=paired["success_delta_pp"] >= 0,
        clean_vs_compact=current * compact["current"]["edits"]
        >= clean * guided["current"]["edits"],
    )
    return dict(result, gates=gates, promote=all(gates.values()), against_compact=paired)
