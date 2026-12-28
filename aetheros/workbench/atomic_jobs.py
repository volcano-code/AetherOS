"""Opt-in R5 review proposals. Only the existing approval service may run repository tests."""

import asyncio
from aetheros.approvals import ApprovalError
from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint, hashes
from . import (
    atomic_agent,
    atomic_edit,
    auto_jobs,
    delivery_agent,
    focus_edit,
    grounded_revision,
    local_execution,
    resolution,
)


VERSION = "R5-01.2"


def descriptor():
    return dict(
        delivery_agent.descriptor(),
        version=VERSION,
        edits=atomic_agent.ROUNDS,
        editor=atomic_edit.VERSION,
        focus=focus_edit.VERSION,
    )


def _binding(job, a, modules):
    decision = a["summary"]["decision"]
    require(
        job["atomic"] is True
        and decision["policy"] == VERSION
        and decision["patch"] == fingerprint(a["diff"])
        and job["sites"]["A"] == job["citation"]
        and a["receipt"] == delivery_agent._receipt(a),
        "changed atomic proposal",
    )
    return fingerprint(
        [
            VERSION,
            atomic_edit.VERSION,
            focus_edit.VERSION,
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
            job["sites"],
            a["receipt"],
            a["tokens"],
            a["elapsed_ms"],
            hashes(modules),
        ]
    )


def candidate(repo, job):
    """Rebuild all modules before either test approval or portable bundle export."""
    try:
        a = job["attempts"][-1]
        code, modules, diff = atomic_edit.render(repo, job["sites"], a["edits"])
        require(
            repo.key == job["repo"]
            and repo.revision == job["revision"]
            and code == a["code"]
            and diff == a["diff"]
            and atomic_edit.from_diff(repo, job["sites"], diff) == (code, modules, diff)
            and job["binding"] == _binding(job, a, modules),
            "proposal drift",
        )
        return modules
    except (
        KeyError,
        IndexError,
        TypeError,
        SyntaxError,
        ValueError,
        RecursionError,
        OverflowError,
    ) as exc:
        raise ApprovalError("project_candidate_changed", 409) from exc


async def _solve(job, repo, vectors, ask, effect):
    ticket = auto_jobs.ticket(job["issue"], "[]")
    with effect("index"):
        point = resolution.locate(repo, ticket, vectors)
    report = resolution.summary(point)
    choices = {str(i): hit["sites"]["A"] for i, hit in enumerate(point["probes"], 1)}
    counts = dict(diagnostics=0, edits=0, model_executions=0, rule_executions=0)
    decision = dict(policy=VERSION, counts=counts, status="invalid")
    summary = dict(
        probes=len(choices),
        resolution=report,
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

    async def request(prompt):
        answer, error, turn = await ask(prompt)
        stage = prompt["stage"]
        a["events"].append(dict(stage=stage, **{k: v for k, v in turn.items() if k != "response"}))
        a["tokens"] += turn["usage"]["total_tokens"]
        a["elapsed_ms"] += turn["elapsed_ms"]
        summary["turns"] += 1
        counts["diagnostics" if stage == "diagnose" else "edits"] += 1
        return answer, error, turn

    if not choices:
        return stop("not_located")
    with effect("diagnose"):
        answer, error, _ = await request(delivery_agent._choose(repo, ticket.issue, choices))
    if not answer:
        return stop(error or "not_located")
    choice = answer["read_function"]
    hit = point["probes"][int(choice) - 1]
    job.update(citation=choices[choice], sites=hit["sites"])
    report["reason"] = "model"
    for i, row in enumerate(report["candidates"], 1):
        row["selected"] = str(i) == choice
    try:
        sources = atomic_edit.sources(repo, job["sites"])
    except atomic_edit.EditError as exc:
        return stop(exc.code)
    for cite in job["sites"].values():
        with effect("read"):
            a["proofs"].extend(local_execution.read(cite, repo.excerpt(cite)))
    a["calls"] = len(a["proofs"])
    ticket = grounded_revision.ground(ticket, hit)
    focused = False

    async def edit_request(prompt):
        # After two static failures use the final request for a single value, when
        # possible. It stays within the original budget and the same validator.
        nonlocal focused
        if counts["edits"] + 1 == atomic_agent.ROUNDS and (table := focus_edit.catalog(sources)):
            focused = True
            small = focus_edit.prompt(ticket, sources, table, job.get("native_feedback"))
            result, error, turn = await request(dict(small, stage=prompt["stage"]))
            if error:
                return None, error, turn
            try:
                changes = focus_edit.decode(table, result)
            except atomic_edit.EditError as exc:
                return None, exc.code, turn
            except (UnicodeError, RecursionError, OverflowError):
                return None, "invalid_text", turn
            return dict(edits=changes), None, turn
        return await request(prompt)

    rows, proposal = await atomic_agent.solve(
        repo,
        ticket,
        hit,
        edit_request,
        feedback=job.get("native_feedback"),
        effect=effect,
    )
    for n, row in enumerate(rows, 1):
        step = dict(round=n, anchors=[], executed=False, layer=row["layer"], error=row["error"])
        if focused and n == atomic_agent.ROUNDS:
            step.update(format="focus")
        if row["error"]:
            summary["errors"].append(row["error"])
        elif proposal:
            step.update(
                anchors=[e["at"] for e in proposal["edits"]],
                operations=[e["op"] for e in proposal["edits"]],
            )
        summary["steps"].append(step)
    if not proposal:
        return stop(rows[-1]["error"])
    decision.update(status="pending", origin="model", patch=fingerprint(proposal["diff"]))
    summary.update(status="pending")
    a.update(edits=proposal["edits"], diff=proposal["diff"], code=proposal["code"])
    a["receipt"] = delivery_agent._receipt(a)
    job.update(status="review", binding=_binding(job, a, proposal["modules"]))


def generate(job, repo, profile, vectors, effect):
    async def propose():
        async with grounded_revision.local_model(*profile) as ask:
            await _solve(job, repo, vectors, ask, effect)

    job.pop("examples", None)
    asyncio.run(propose())
