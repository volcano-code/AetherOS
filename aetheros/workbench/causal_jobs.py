"""Opt-in diagnostic proposals. Keep project checks behind the usual approvals."""

import asyncio
from aetheros.approvals import ApprovalError
from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint, hashes

from .causal_outcomes import witnesses
from . import (
    atomic_edit,
    auto_jobs,
    causal_agent,
    causal_context,
    causal_edit,
    causal_retry,
    delivery_agent,
    execution_context,
    grounded_revision,
    live_resolution,
    local_execution,
    resolution,
)


ACTIONS = ("causal", "causal_retry", "causal_context")


def descriptor():
    return dict(
        delivery_agent.descriptor(),
        version=causal_agent.VERSION,
        diagnostics=causal_agent.DIAGNOSES,
        edits=causal_agent.EDITS,
        executions=causal_agent.EDITS,
        alternatives=1,
        examples_required=True,
    )


def retry_descriptor():
    return dict(
        descriptor(),
        version=causal_retry.VERSION,
        diagnostics=causal_retry.REVISITS,
        edits=causal_retry.EDITS,
        executions=causal_retry.EDITS,
        alternatives=causal_retry.OPTIONS,
    )


def context_descriptor():
    return dict(retry_descriptor(), version=causal_context.VERSION, actual_required=True)


def _context(repo, sites):
    original = atomic_edit.sources(repo, sites)
    return causal_context.resolve(repo, "\n".join(original[k] for k in sorted(original)))


def _version(job):
    if "module_context" in job:
        require(job["module_context"] is True and job.get("retry") is True, "invalid module mode")
        return causal_context.VERSION
    return causal_retry.VERSION if job.get("retry") is True else causal_agent.VERSION


def _binding(repo, job, a, modules):
    decision = a["summary"]["decision"]
    retry = job.get("retry") is True
    version = _version(job)
    if version == causal_context.VERSION:
        actual = _context(repo, job["sites"]).receipt()
        require(fingerprint(actual) == fingerprint(decision["constants"]), "changed constant slice")
    else:
        require("constants" not in decision, "unexpected constant slice")
    if retry:
        choice = a["summary"]["steps"][-1]["format"] == "option"
        require(
            decision["method"] == ("selected" if choice else "written")
            and decision["origin"] == ("grammar" if choice else "model"),
            "changed action source",
        )
    else:
        require(
            "retry" not in job and decision["origin"] == "model" and "method" not in decision,
            "changed planner",
        )
    require(
        job.get("causal") is True
        and job.get("atomic") is True
        and job.get("reliable") is True
        and job.get("delivery") is True
        and not job.get("scoped")
        and job["sites"]["A"] == job["citation"]
        and decision["policy"] == version
        and decision["patch"] == fingerprint(a["diff"])
        and a["receipt"] == delivery_agent._receipt(a),
        "changed diagnostic proposal",
    )
    return fingerprint(
        [
            version,
            atomic_edit.VERSION,
            job["repo"],
            job["revision"],
            job["issue"],
            job["model"],
            job["contract"],
            job["id"],
            job["round"],
            job.get("parent"),
            job.get("parent_binding"),
            job.get("native_feedback"),
            fingerprint(job["public_examples"]),
            job["sites"],
            a["receipt"],
            a["tokens"],
            a["elapsed_ms"],
            hashes(modules),
        ]
    )


def candidate(repo, job):
    try:
        a = job["attempts"][-1]
        code, modules, diff = causal_edit.render(repo, job["sites"], a["edits"])
        require(
            repo.key == job["repo"]
            and repo.revision == job["revision"]
            and code == a["code"]
            and diff == a["diff"]
            and job["binding"] == _binding(repo, job, a, modules),
            "proposal drift",
        )
        return modules
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        SyntaxError,
        RecursionError,
        OverflowError,
        StopIteration,
        AttributeError,
    ) as exc:
        raise ApprovalError("project_candidate_changed", 409) from exc


def _step(index, row):
    """Only allowlisted categories, line labels and counts, never prompts or raw test data."""
    route = row.get("route")
    turns = [x for x in (route and route["turn"], row["turn"]) if x]
    step = dict(
        round=index,
        stage=row["stage"],
        error=row["error"],
        executed=row["executed"],
        result=row["status"],
        layer=row["layer"],
        anchors=[],
        tokens=sum(t["usage"]["total_tokens"] for t in turns),
        elapsed_ms=sum(t["elapsed_ms"] for t in turns),
    )
    if row["stage"] in causal_agent.PLANNING:
        plan = row["plan"]
        info = row["evidence"]
        step.update(
            anchors=[plan["at"]],
            tool=plan["tool"],
            fault=plan["fault"],
            goal=plan["goal"],
            evidence=dict(
                failed=len(info["failed"]),
                stable=len(info["stable"]),
                edges={k: len(v) for k, v in info.get("edges", {}).items()},
                controls=info.get("controls", []),
                unseen=info.get("unseen", []),
                repeated=info.get("repeated", False),
                calls=info.get("calls", []),
                uses=info.get("uses", []),
                omitted=len(info.get("recursive_defaults", [])),
                definitions=info.get("definitions", []),
                signals=info.get("signals", []),
                origins=len(info.get("origin", [])),
            ),
        )
        return step
    candidates = row["candidates"]
    step.update(
        anchors=[row["at"]] if "at" in row else [],
        format=row["selected"],
        alternatives=len(candidates),
        rejections=[c["error"] for c in candidates if c["error"]],
        normalized=bool(
            row["repairs"]
            or any(c.get("repairs") for c in candidates if c["role"] == row["selected"])
        ),
    )
    if route:
        step["route"] = dict(
            offered=len(route["offered"]),
            choice=route["pick"],
            prediction=route["prediction"],
            outcome=route.get("outcome"),
            error=route["error"],
        )
    if row.get("origin") == "selected":
        info = row["evidence"]
        step.update(
            intervention=row["kind"],
            reached=dict(failed=len(info["failed"]), stable=len(info["stable"]), tool=row["tool"]),
        )
    step["relationship"] = row.get("relationship")
    if row["executed"]:
        step["witnesses"] = witnesses(row)
        for name in ("failed", "repaired", "regressed"):
            step[name] = len(row["feedback"][name])
    return step


async def _solve(job, repo, vectors, ask, effect):
    ticket = auto_jobs.ticket(job["issue"], job["public_examples"])
    require(ticket.inputs, "missing public witnesses")
    search = live_resolution.Search(vectors, effect)
    probe = search.trace
    if job.get("module_context"):
        require(ticket.actual, "missing parent values")

        def probe(program, driver, rows):
            scope = causal_context.resolve(repo, program)
            return scope.trace(program, driver, rows, run=search.trace)

    point = search.locate(repo, ticket, search, probe)
    counts = dict(diagnostics=0, edits=0, model_executions=0, rule_executions=0)
    retry = job.get("retry") is True
    strategy = causal_retry if retry else causal_agent
    decision = dict(policy=_version(job), status="invalid", counts=counts)
    if retry:
        counts["written"] = 0
    summary = dict(
        probes=len(point["probes"]),
        resolution=resolution.summary(point),
        trials=[],
        steps=[],
        turns=0,
        errors=[],
        lines=[],
        status="invalid",
        decision=decision,
    )
    a = dict(
        summary=summary,
        events=[],
        tokens=0,
        elapsed_ms=0,
        proofs=[],
        calls=0,
        error=None,
        diff="",
        code={},
        edits=[],
    )
    job["attempts"].append(a)

    def stop(reason):
        a.update(error=reason, receipt=delivery_agent._receipt(a))
        job.update(status="invalid", binding=fingerprint([job["id"], a["receipt"]]))

    if point["choice"] is None:
        return stop(point["reason"] if point["probes"] else "not_located")
    hit = point["probes"][point["choice"]]
    job.update(sites=hit["sites"], citation=hit["sites"]["A"])
    execute = execution_context.spectrum
    if job.get("module_context"):
        scope = _context(repo, hit["sites"])
        decision["constants"] = scope.receipt()
        execute = scope.trace
    for i, c in enumerate(summary["resolution"]["candidates"]):
        c["selected"] = i == point["choice"]
    for cite in job["sites"].values():
        with effect("read"):
            a["proofs"].extend(local_execution.read(cite, repo.excerpt(cite)))
    a["calls"] = len(a["proofs"])

    async def request(prompt):
        answer, error, turn = await ask(prompt)
        stage = prompt["stage"]
        a["events"].append(dict(stage=stage, **{k: v for k, v in turn.items() if k != "response"}))
        a["tokens"] += turn["usage"]["total_tokens"]
        a["elapsed_ms"] += turn["elapsed_ms"]
        if stage in causal_agent.PLANNING:
            counts["diagnostics"] += 1
        else:
            counts["edits"] += 1
            if retry:
                counts["written"] += 1
        summary["turns"] += 1
        return answer, error, turn

    try:
        rows, proposal = await strategy.solve(
            repo,
            grounded_revision.ground(ticket, hit),
            hit,
            request,
            trace=execute,
            feedback=job.get("native_feedback"),
            effect=effect,
        )
    except atomic_edit.EditError as exc:
        return stop(exc.code)
    for index, row in enumerate(rows, 1):
        summary["steps"].append(_step(index, row))
        if row.get("origin") == "selected":
            counts["edits"] += 1
            counts["rule_executions"] += int(row["executed"])
        else:
            counts["model_executions"] += int(row["executed"])
        if row["error"]:
            summary["errors"].append(row["error"])
    if not proposal:
        return stop(rows[-1]["error"] if rows else "no_reached_statement")
    summary["steps"][-1]["operations"] = [e["op"] for e in proposal["edits"]]
    decision.update(status="pending", origin="model", patch=fingerprint(proposal["diff"]))
    if retry:
        decision["method"] = rows[-1]["origin"]
        if decision["method"] == "selected":
            decision["origin"] = "grammar"
    summary.update(status="pending")
    a.update(edits=proposal["edits"], diff=proposal["diff"], code=proposal["code"])
    a["receipt"] = delivery_agent._receipt(a)
    job.update(status="review", binding=_binding(repo, job, a, proposal["modules"]))


def generate(job, repo, profile, vectors, effect):
    async def propose():
        async with grounded_revision.local_model(*profile) as ask:
            await _solve(job, repo, vectors, ask, effect)

    job.pop("examples", None)
    asyncio.run(propose())
