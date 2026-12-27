"""Preview and authorize exactly one read-only native test operation."""

import re

from aetheros.approvals import ApprovalError
from aetheros.history.admit_runner import fingerprint
from . import native_tests


def preview(registry, body):
    try:
        plan = registry.compare(body["repo"], body["reference"], body["suite"])
    except ValueError as exc:
        raise ApprovalError("invalid_native_suite", 400) from exc
    draft = dict(
        plan.description,
        image=native_tests.PYTEST_IMAGE,
        environment=native_tests.environment(plan),
        runs=1 if body["repo"] == body["reference"] else 2,
    )
    return dict(draft, binding=fingerprint(draft))


def reserve(registry, body, jobs):
    draft = preview(registry, body)
    if not re.fullmatch("[a-f0-9]{32}", body["id"]):
        raise ApprovalError("invalid_project_request", 400)
    if body["id"] in jobs:
        raise ApprovalError("duplicate_request", 409)
    if draft["binding"] != body["binding"]:
        raise ApprovalError("stale_project_review", 409)
    return dict(
        id=body["id"],
        status="testing",
        native=True,
        repo=body["repo"],
        revision=draft["parent_revision"],
        reference=body["reference"],
        suite=draft["suite"],
        binding=body["binding"],
        plan=draft,
        issue=draft["suite"],
        model="pytest",
        round=1,
        citation=dict(symbol=draft["suite"]),
        attempts=[{}],
    )


def execute(registry, job, guard):
    draft = preview(registry, job)
    if draft != job["plan"] or draft["binding"] != job["binding"]:
        raise ApprovalError("stale_project_review", 409)
    plan = registry.compare(job["repo"], job["reference"], job["suite"])
    last = job["attempts"][-1]
    before = last["before"] = native_tests.run(plan, plan.parent)
    if before["status"] != "completed":
        job["status"] = before["status"]
    elif draft["runs"] == 1:
        job["status"] = "baseline_failed" if before["failed"] else "unreproduced"
    else:
        guard()
        after = last["after"] = native_tests.run(plan, plan.reference)
        job["status"] = native_tests.verdict(before, after)
    last["receipt"] = fingerprint([draft, before, last.get("after"), job["status"]])


def attach(registry, job):
    key = job["repo"]
    job["native_binding"] = None
    job["test_problem"] = registry.blocked.get(key)
    if not job["test_problem"] and not registry.selectors(key):
        job["test_problem"] = "no_tests"
    if not job["test_problem"]:
        try:
            job["native_binding"] = native_tests.environment(registry.compare(key, key, "tests"))
        except ValueError:
            job["test_problem"] = "incompatible_environment"


def approved_plan(registry, job):
    key = job["repo"]
    if job.get("test_problem") or not job.get("native_binding"):
        raise ApprovalError("invalid_project_decision", 409)
    try:
        plan = registry.compare(key, key, "tests")
    except ValueError as exc:
        raise ApprovalError("stale_project_review", 409) from exc
    if native_tests.environment(plan) != job["native_binding"]:
        raise ApprovalError("stale_project_review", 409)
    return plan


def test_candidate(registry, job, modules, guard):
    plan = approved_plan(registry, job)
    if not modules or not modules.keys() <= plan.parent.keys():
        raise ApprovalError("invalid_project_decision", 409)
    last = job["attempts"][-1]
    before = last["before"] = native_tests.run(plan, plan.parent)
    if before["status"] != "completed":
        job["status"] = before["status"]
        return
    guard()
    after = last["after"] = native_tests.run(plan, plan.parent | modules)
    result = native_tests.verdict(before, after)
    if result == "reference_failed":
        last["error"] = "test_failed"
    job["status"] = {"reference_failed": "failed", "reproduced": "passed"}.get(result, result)
    if job.get("recover") and result in ("reference_failed", "reproduced", "unreproduced"):
        from .review_cycle import receipt

        guard()
        last["native_receipt"] = receipt(job, plan, modules)
