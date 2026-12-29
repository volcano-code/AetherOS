"""Evidence-led local repair. Two diagnostic calls and three single-run edits at most."""

from contextlib import nullcontext

from aetheros.history.admit_runner import fingerprint
from aetheros.history.fourteen_trace import failures

from . import (
    atomic_edit,
    causal_edit,
    causal_prompt,
    execution_context,
    recovery_agent,
    reliable_agent as previous,
    reliable_edit,
)
from .causal_evidence import Profile
from .delivery_agent import _excerpt
from .edit_policy import EditError, check

VERSION = "R5-03.1"
DIAGNOSES = 2
EDITS = 3
PLANNING = ("diagnose", "reconsider")


async def _ask(ask, request, effect, rows):
    stage = request["stage"]
    with effect(stage) if effect else nullcontext():
        _, error, turn = await ask(request)
    row = dict(
        stage=stage,
        turn=turn,
        executed=False,
        status="rejected",
        layer="response",
        selected=None,
        error=None,
        candidates=[],
        repairs=[],
    )
    rows.append(row)
    try:
        check(error in (None, "invalid_reply", "output_truncated"), "response", "invalid_reply")
        check(error != "output_truncated", "response", "output_truncated")
        answers, row["repairs"] = reliable_edit.envelope(request["schema"], turn)
    except EditError as exc:
        row.update(layer=exc.layer, error=exc.code)
        return row, None
    return row, answers


def _select(repo, sites, sources, answers, row, rows, feedback):
    prior = {r["syntax"] for r in rows if "syntax" in r}
    exhausted = {
        r["hypothesis"] for r in rows if r["error"] in ("ineffective_output", "repeated_output")
    }
    blocked = {
        c["request"]: c.get("prior", c["error"])
        for r in rows
        for c in r["candidates"]
        if c["error"] and "syntax" not in c
    }
    accepted = []
    for role in ("fix", "other"):
        reply = answers[role]
        key = fingerprint({k: v.strip() for k, v in reply.items()})
        item = dict(at=reply["at"], role=role, request=key, layer="review", error=None)
        row["candidates"].append(item)
        try:
            if key in blocked:
                item["prior"] = blocked[key]
                raise EditError("policy", "duplicate_rejection")
            prepared = causal_edit.normalize(sources, reply)
            key = previous._proposal_key(prepared[0])
            item["request"] = key
            if key in blocked:
                item["prior"] = blocked[key]
                raise EditError("policy", "duplicate_rejection")
            proposal = causal_edit.build(repo, sites, sources, reply, prepared=prepared)
            syntax = previous._syntax(proposal["code"])
            hypothesis = previous._hypothesis(proposal["edits"][0])
            item.update(syntax=syntax, hypothesis=hypothesis, repairs=proposal["repairs"])
            check(
                syntax not in prior
                and not (
                    feedback and feedback.get("syntax") == recovery_agent.syntax(proposal["code"])
                ),
                "policy",
                "duplicate_ast",
            )
            check(hypothesis not in exhausted, "policy", "duplicate_hypothesis")
            prior.add(syntax)
            accepted.append((item, proposal))
        except EditError as exc:
            item.update(error=exc.code, layer=exc.layer)
        except (
            SyntaxError,
            TypeError,
            ValueError,
            RecursionError,
            OverflowError,
            KeyError,
            IndexError,
            StopIteration,
        ):
            item.update(error="compile_error", layer="syntax")
    if not accepted:
        item = row["candidates"][0]
        row.update(error=item["error"], layer=item["layer"])
        return None
    item, proposal = accepted[0]
    row.update(
        selected=item["role"],
        at=item["at"],
        layer="review",
        status="review",
        patch=fingerprint(proposal["diff"]),
        hypothesis=item["hypothesis"],
        syntax=item["syntax"],
    )
    return proposal


def _reject(row, answers, sources):
    if not row["candidates"]:
        return dict(error=row["error"])
    clean = {k: dict(at=r["at"], python=r["python"]) for k, r in answers.items()}
    return previous._rejection(row["candidates"], clean, sources)


def _outcome(row, answers):
    facts = row["feedback"]
    return dict(
        error=row["error"],
        at=row["at"],
        change=answers[row["selected"]],
        counterexample=facts["counterexample"],
        repaired=facts["repaired"],
        regressed=facts["regressed"],
    )


async def solve(repo, ticket, hit, ask, *, trace, feedback=None, effect=None, diagnostic=True):
    """Select a diagnostic tool, test a falsifiable patch, then reconsider on negative evidence."""
    sources = atomic_edit.sources(repo, hit["sites"])
    parent = hit.get("observations", [])
    check(
        trace is not None
        and previous._confirmed(parent, len(ticket.inputs))
        and len(ticket.expected) == len(parent)
        and (not ticket.actual or not failures(parent, ticket.actual))
        and failures(parent, ticket.expected),
        "execution",
        "invalid_parent",
    )
    profile = Profile(
        sources,
        parent,
        ticket.expected,
        ticket.issue,
        aliases={"B": hit.get("edge", {}).get("name")},
    )
    if not profile.ranked:
        return [], None
    hit = dict(hit, grounding=previous._ground(repo, hit, sources))
    rows = []
    history = []
    plan = evidence = None
    diagnose = "diagnose" if diagnostic else None
    diagnostics = 0

    def prompt(stage):
        return causal_prompt.request(
            stage, profile, ticket, sources, hit, history, feedback, plan, evidence
        )

    for i in range(EDITS):
        if diagnose:
            request = prompt(diagnose)
            row, result = await _ask(ask, request, effect, rows)
            wanted = causal_prompt.goal(ticket.expected[profile.failed[0]])
            if result and result["goal"] != wanted:
                row.update(layer="contract", error="contradicted_goal")
                result = None
            if result:
                row["layer"] = "evidence"
                plan = dict(result, invariant=_excerpt(result["invariant"], 180))
            else:
                # Ranking is a diagnostic fallback only. Never synthesize repair code.
                at = request["schema"]["properties"]["at"]["enum"][0]
                plan = dict(
                    at=at,
                    tool="exception" if at in profile.origins else "data",
                    fault="unresolved",
                    goal=wanted,
                    invariant="Check the public examples.",
                )
            evidence = profile.inspect(plan["at"], plan["tool"])
            row.update(plan=plan, evidence=evidence, status="diagnosed" if result else "fallback")
            diagnostics += 1
            diagnose = None
        row, answers = await _ask(ask, prompt("edit" if i == 0 else "correct"), effect, rows)
        row["diagnostic"] = diagnostics
        if not answers:
            history.append(dict(error=row["error"]))
            continue
        proposal = _select(repo, hit["sites"], sources, answers, row, rows[:-1], feedback)
        if not proposal:
            history.append(_reject(row, answers, sources))
            continue
        if plan:
            row["relationship"] = profile.relationship(plan["at"], row["at"])
        program = execution_context.bundle(repo, hit, proposal["code"])
        with effect("candidate") if effect else nullcontext():
            observed = trace(program, ticket.driver(hit["sites"]["A"]), ticket.inputs)
        row["layer"] = "execution"
        if not previous._confirmed(observed, len(ticket.inputs)):
            row.update(error="incomplete_execution", status="inconclusive")
            return rows, None
        error, facts = previous._diagnose(ticket, parent, observed, rows[:-1])
        row.update(
            executed=True,
            observed=observed,
            error=error,
            feedback=facts,
            status="failed" if error else "public_pass",
        )
        if not error:
            return rows, proposal
        history.append(_outcome(row, answers))
        if diagnostic and diagnostics < DIAGNOSES:
            diagnose = "reconsider"
    return rows, None
