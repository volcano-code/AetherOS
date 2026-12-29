"""One optional repair after known, authorized native failure. No authority carries over."""

import re
from uuid import UUID

from aetheros.approvals import ApprovalError
from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint, hashes
from . import native_jobs, native_tests, recovery_agent


def verify_run(plan, sources, run):
    require(
        run["status"] == "completed"
        and run["cleaned"] is True
        and run["exited"] is True
        and str(UUID(run["run"])) == run["run"]
        and run["environment"] == native_tests.environment(plan)
        and run["image"] == native_tests.PYTEST_IMAGE
        and run["source"] == fingerprint(hashes(sources))
        and run["backend"]
        == native_tests.DockerTestBackend(
            native_tests.PYTEST_IMAGE, limits=native_tests.LIMITS
        ).digest
        and all(re.fullmatch(r"[0-9a-f]{64}", run[k]) for k in ("suite", "outcomes"))
        and type(run["total"]) is type(run["failed"]) is int
        and 0 <= run["failed"] <= run["total"]
        and run["total"] > 0
        and run["skipped"] == 0
        and not run.get("deselected")
        and type(run["failures"]) is list
        and len(run["failures"]) <= run["failed"]
        and all(
            re.fullmatch(r"tests/[\w/]+\.py(?:::\w+){1,2}", name, re.ASCII)
            for name in run["failures"]
        ),
        "invalid run binding",
    )


def receipt(job, plan, modules):
    last = job["attempts"][-1]
    before, after = last["before"], last["after"]
    verify_run(plan, plan.parent, before)
    verify_run(plan, plan.parent | modules, after)
    reason = native_tests.verdict(before, after)
    require(reason in ("reference_failed", "reproduced", "unreproduced"), "incomparable receipts")
    return fingerprint(
        [job["binding"], job["native_binding"], plan.description, before, after, reason]
    )


def verify(registry, job, modules):
    try:
        plan = native_jobs.approved_plan(registry, job)
        last = job["attempts"][-1]
        require(last["native_receipt"] == receipt(job, plan, modules), "changed tests")
        return plan
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ApprovalError("stale_project_review", 409) from exc


def revise(registry, jobs, body, candidate, models, contract=None):
    ident = body["proposal"]
    if not re.fullmatch("[a-f0-9]{32}", ident):
        raise ApprovalError("invalid_project_request", 400)
    if ident in jobs:
        raise ApprovalError("duplicate_request", 409)
    job = jobs.get(body["id"])
    if (
        not job
        or not job.get("recover")
        or job["status"] != "failed"
        or job["round"] != 1
        or job.get("binding") != body["binding"]
        or job.get("parent")
        or job.get("successor")
        or job["model"] not in {m["id"] for m in models if m["ready"]}
    ):
        raise ApprovalError("stale_project_review", 409)
    modules = candidate(job)
    last = job["attempts"][-1]
    if job.get("contract"):
        from . import acceptance

        try:
            entry = acceptance.inspect(contract(job), job, modules, "public")
            require(entry["seal"] == last["native_receipt"], "not the same execution")
            before, after = entry["before"], entry["after"]
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise ApprovalError("stale_project_review", 409) from exc
    else:
        verify(registry, job, modules)
        before, after = last["before"], last["after"]
    if (
        native_tests.verdict(before, after) != "reference_failed"
        or last.get("error") != "test_failed"
    ):
        raise ApprovalError("invalid_project_decision", 409)
    evidence = dict(
        receipt=last["native_receipt"],
        patch=last["summary"]["decision"]["patch"],
        syntax=recovery_agent.syntax(last["code"]),
        failed=after["failed"],
        total=after["total"],
        tests=after["failures"],
        changes=[
            line[:160]
            for line in last["diff"].splitlines()
            if line.startswith("+") and not line.startswith("+++")
        ][:4],
    )
    child = {
        key: job[key]
        for key in (
            "repo",
            "revision",
            "issue",
            "model",
            "auto",
            "linked",
            "expression",
            "guided",
            "resolve",
            "recover",
            "native_binding",
            "test_problem",
            "public_examples",
        )
    }
    if job.get("delivery"):
        child["delivery"] = True
        if job.get("atomic"):
            child["atomic"] = True
            if job.get("reliable"):
                child["reliable"] = True
                if job.get("causal"):
                    child["causal"] = True
                    if job.get("retry"):
                        child["retry"] = True
                        if job.get("module_context"):
                            child["module_context"] = True
                if job.get("scoped"):
                    child["scoped"] = True
    if "contract" in job:
        child["contract"] = job["contract"]
    child.update(
        parent=job["id"],
        parent_binding=job["binding"],
        native_feedback=evidence,
        id=ident,
        round=2,
        status="generating",
        attempts=[],
        citation=dict(symbol="自主定位"),
        examples=job["public_examples"],
    )
    job.update(status="superseded", successor=ident)
    return job, child
