"""Interactive policy, revised after the sealed R4-15 experiment. Never used to rescore it."""

from dataclasses import replace
from math import log
import re

from . import autopilot as base
from .local_repository import terms


def tokens(text):
    return terms(text) | terms(re.sub(r"([a-z])([A-Z])", r"\1 \2", text))


def shortlist(repo, issue):
    """Reward several independent clues. Avoid promoting a common verb over all context."""
    query = tokens(issue) - {
        "should",
        "would",
        "only",
        "must",
        "when",
        "using",
        "will",
        "use",
        "does",
        "but",
    }
    items = [(entry, tokens(entry[0]["symbol"]), entry[2], entry[3]) for entry in repo.index]
    weights = {
        w: log(1 + len(items) / (1 + sum(w in n or w in p or w in b for _, n, p, b in items)))
        for w in query
    }
    ranked = []
    for entry, n, p, b in items:
        cite = entry[0]
        matched = sorted(query & (n | p | b))
        if not matched:
            continue
        score = sum(weights[w] * (3 if w in n else 1.6 if w in p else 1) for w in matched)
        score *= 1 + 0.15 * min(5, len(matched) - 1)
        name = cite["symbol"].split(".")[-1].lower()
        if "_" in name and name in query:
            score += 20
        ranked.append((-score, cite["path"], cite["start"], entry))
    return [r[-1] for r in sorted(ranked)[: base.MAX_PROBES]]


def locate(repo, ticket, trace):
    # Keep only a unique reproducer when the only evidence is a generic exception.
    hits, weak = [], []
    errors_only = ticket.actual and all(v[0] == "error" for v in ticket.actual)
    for entry in shortlist(repo, ticket.issue):
        view = replace(repo, index=[entry])
        query = ticket.issue + " " + entry[0]["symbol"]
        response = base.locate(view, replace(ticket, issue=query), trace)
        hits.extend(response["probes"])
        if response["choice"] is None:
            continue
        obs = hits[-1].get("observations", [])
        if errors_only or (
            not ticket.actual
            and obs
            and len(base.search.ft.failures(obs, ticket.expected)) == len(obs)
        ):
            weak.append(len(hits) - 1)
            continue
        return dict(probes=hits, choice=len(hits) - 1)
    return dict(probes=hits, choice=weak[0] if len(weak) == 1 else None)


def guided_chat(ask):
    previous = None

    async def send(prompt):
        nonlocal previous
        stage = prompt["stage"]
        if stage == "revise" and previous:
            labels = prompt["schema"]["properties"]["at"]["enum"]
            others = [n for n in labels if n != previous["at"]]
            if others and '"error": "wrong_result"' not in prompt["context"]:
                prompt = dict(
                    prompt,
                    schema=base.obj(at=dict(type="string", enum=others), new=dict(type="string")),
                )
            prompt = dict(
                prompt,
                system=prompt["system"]
                + " Use the failure observation. Preserve existing calls. A header ending with a colon must keep its block. Try a different guard, operand or return value.",
            )
        answer, error, receipt = await ask(prompt)
        if answer and stage == "edit":
            previous = base.anchored.clean(answer)
        elif answer and stage == "revise" and previous and base.anchored.clean(answer) == previous:
            return None, "duplicate", receipt
        return answer, error, receipt

    return send


async def generate(repo, ticket, profile, root=None):
    location = locate(repo, ticket, base.probe)
    if location["choice"] is None:
        return location, None, None
    client = base.models.transport(profile, root)
    async with client.session(profile.arm) as (complete, session):
        ask = guided_chat(base.requester(client, profile.arm, complete))
        audit, code = await base.repair(repo, ticket, location, base.probe, base.engine.read, ask)
    base.require(
        session["removed"]
        and session["exited"]
        and all(t["version"] == session["version"] for t in audit["turns"]),
        "incomplete session",
    )
    return location, audit, code
