"""Versioned public repair policy for interactive use and prospective evaluation."""

from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import asdict, replace

from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint

from . import decision_events
from . import long_agent as prior
from . import revision_agent as agent

VERSION = "R4-19"


def descriptor():
    return dict(
        version=VERSION,
        probes=prior.autopilot.MAX_PROBES,
        executions=prior.MAX_RUNS,
        diagnostics=1,
        edits=prior.ROUNDS,
        output_tokens=prior.LIMIT,
    )


def ground(ticket, hit):
    if "edge" not in hit or "B" not in hit["sites"]:
        return ticket
    local = hit["edge"]["name"]
    symbol = hit["sites"]["B"]["symbol"]
    if local == symbol or len(local) + len(symbol) > 160:
        return ticket
    return replace(
        ticket,
        issue=ticket.issue
        + "\nBinding: A calls B via "
        + local
        + ". Inside A keep the exact call name "
        + local
        + "(...). "
        + symbol
        + " is the definition in B, not a local name in A. Edit B separately.",
    )


@asynccontextmanager
async def local_model(profile, root=None):
    """Defer the offline model session until the first diagnostic, after localization."""
    request = session = None
    async with AsyncExitStack() as stack:

        async def ask(prompt):
            nonlocal request, session
            if request is None:
                client = prior.transport(profile, root)
                complete, session = await stack.enter_async_context(client.session(profile.arm))
                request = prior.autopilot.requester(client, profile.arm, complete)
            answer, error, turn = await request(prompt)
            require(turn["version"] == session["version"], "model version changed")
            return answer, error, turn

        yield ask
    if session is not None:
        require(session["removed"] and session["exited"], "incomplete session")


async def decide(repo, ticket, ask, read, trace, encode, *, solver=None, locator=None):
    """Only a parent snapshot and public evidence enter here. No grader or approval rights."""
    location = (locator or prior.ctx.locate)(repo, ticket, encode, trace)
    require(len(location["probes"]) <= descriptor()["probes"], "probe budget")
    choice = location["choice"]
    enriched = ground(ticket, location["probes"][choice]) if choice is not None else ticket
    prompts, executions = [], []

    async def issue(prompt):
        require(len(prompts) < 1 + prior.ROUNDS, "request budget")
        prompts.append(fingerprint(prompt))
        return await ask(prompt)

    def run(text, driver, rows):
        require(len(executions) < prior.MAX_RUNS, "execution budget")
        result = trace(text, driver, rows)
        executions.append(result is not None)
        return result

    audit, changes = await (solver or agent).solve(
        repo, enriched, location, issue if ask else None, run, read
    )
    if location["ambiguous"]:
        audit["status"] = "ambiguous"
    require(len(executions) == audit.get("runs", 0), "incomplete execution audit")
    audit["alias_grounded"] = enriched is not ticket
    rows = decision_events.events(audit, {i for i, ok in enumerate(executions) if not ok})
    selected = audit["selected"]
    pick = audit["attempts"][selected] if selected is not None else {}
    # Exclude volatile durations, session nonces and raw evidence from the portable comparison.
    search = location["search"]
    evidence = dict(
        choice=choice,
        ambiguous=location["ambiguous"],
        probes=location["probes"],
        order=search.get("order"),
        top=search.get("top"),
        scores=search.get("encoder", {}).get("cosines"),
    )
    audit["events"] = rows
    audit["decision"] = dict(
        policy=solver.VERSION if solver else VERSION,
        input_sha256=fingerprint([repo.key, asdict(ticket)]),
        location_sha256=fingerprint(evidence),
        tool_sha256=fingerprint([audit.get("tool"), audit.get("evidence")]),
        prompts=prompts,
        alias_grounded=audit["alias_grounded"],
        status=audit["status"],
        origin=pick.get("origin"),
        patch=pick.get("patch"),
        errors=[r["error"] for r in audit["rejected"]],
        counts=decision_events.counts(rows),
    )
    return location, audit, changes


async def generate(repo, ticket, profile, root=None):
    async with local_model(profile, root) as ask:
        return await decide(
            repo,
            ticket,
            ask,
            prior.autopilot.engine.read,
            prior.ctx.spectrum,
            prior.call_search.bge._run,
        )
