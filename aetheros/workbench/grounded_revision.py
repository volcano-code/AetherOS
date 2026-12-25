"""Post-evaluation workbench adapter for import aliases. No automatic rewriting of model output."""

from dataclasses import replace
from aetheros.history.admission import require
from . import revision_agent as agent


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


async def generate(repo, ticket, profile, root=None):
    prior = agent.prior
    location = prior.ctx.locate(repo, ticket, prior.call_search.bge._run)
    if location["choice"] is None:
        return location, None, None
    hit = location["probes"][location["choice"]]
    enriched = ground(ticket, hit)
    client = prior.transport(profile, root)
    async with client.session(profile.arm) as (complete, session):
        audit, changes = await agent.solve(
            repo, enriched, location, prior.autopilot.requester(client, profile.arm, complete)
        )
    require(
        session["removed"]
        and session["exited"]
        and all(t["version"] == session["version"] for t in audit["turns"]),
        "incomplete session",
    )
    audit["alias_grounded"] = enriched is not ticket
    return location, audit, changes
