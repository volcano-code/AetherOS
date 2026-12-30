"""Optional independent correction after a failed portfolio. Never replace a public pass."""

from scripts import aetheros_portfolio as first
from aetheros.history.admit_runner import fingerprint

VERSION = "R5-09.2"


def feedback(prompt, previous, turns):
    observations = [
        dict(
            change=r["selected"],
            result=r["error"],
            counterexample=r.get("feedback", {}).get("counterexample"),
        )
        for r in previous
    ]
    if turns:
        observations.append(
            dict(rejected=turns[-1].get("rejected"), answer=turns[-1].get("answer"))
        )
    intro = "First round failed. Explain the failure by tracing the value internally, then correct a different operation. Do not repeat a failed change. Prior trials: "
    prompt = dict(prompt, stage="correct")
    text = intro + first.base.brief(observations, 1120) + "\n" + prompt["context"]
    prompt["context"] = text.encode()[:5270].decode(errors="ignore")
    return prompt


async def correct(repo, ticket, hit, info, previous, turns, ask, trace):
    if any(not r["executed"] or not r["error"] for r in previous):
        raise ValueError("correction requires a confirmed failure")

    async def revise(prompt):
        return await ask(feedback(prompt, previous, turns))

    options, rows = await first.generate(repo, ticket, hit, info, revise if ask else None)
    excluded = {r["patch"] for r in previous}
    options = {
        k: [(p, parts) for p, parts in v if fingerprint(p["diff"]) not in excluded]
        for k, v in options.items()
    }
    result, p = first.compete(repo, ticket, hit, options, "hybrid" if ask else "rules", trace)
    if rows:
        tried = [r for r in result["attempts"] if r["origin"] == "model"]
        rows[0].update(
            executed=any(r["executed"] for r in tried), selected=[r["selected"] for r in tried]
        )
    return rows, result, p


async def solve(repo, ticket, hit, ask, trace):
    rows, p, info = await first.solve(repo, ticket, hit, ask, trace)
    previous = info["attempts"]
    if p or any(not r["executed"] for r in previous):
        return rows, p, info
    extra, result, p = await correct(repo, ticket, hit, info, previous, rows, ask, trace)
    info["round_two_start"] = len(previous)
    if p:
        info["choice"] = len(previous) + result["choice"]
    previous.extend(result["attempts"])
    info["probes"] = [r for r in previous if r["origin"] == "rules"]
    return rows + extra, p, info
