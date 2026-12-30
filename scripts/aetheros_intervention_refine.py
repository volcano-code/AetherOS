"""Optional extra workbench turn, outside the two-candidate paired study."""

from scripts import aetheros_intervention as engine
from scripts.aetheros_intervention import base, search, EditError, check

VERSION = "R5-07.2+refine"


async def solve(repo, ticket, hit, ask, trace):
    rows, p, info = await engine.solve(repo, ticket, hit, ask, trace)
    if p or not rows or rows[-1]["error"] == "incomplete_execution":
        return rows, p, info
    ticket = base.grounded_revision.ground(ticket, hit)
    sources, profile, points = base.analyze(repo, ticket, hit)
    prior = info["probes"] + rows
    excluded = set()
    if info["probes"]:
        options = search.fragments.catalog(
            repo,
            hit["sites"],
            sources,
            profile,
            issue=ticket.issue,
            observations=hit["observations"],
        )
        excluded.add(options[0].syntax)
    last = rows[-1]
    if last.get("selected"):
        excluded.add(
            search.fragments.identity(
                base.compile_group(repo, hit, sources, profile, last["selected"])
            )
        )
    history = [
        dict(
            answer=last.get("selected", last["answer"]),
            error=last["error"],
            feedback=last.get("feedback", {}),
        )
    ]
    prompt = base.request(ticket, hit, sources, points, history)
    evidence = [
        dict(
            change=r.get("selected"),
            failed=r["error"],
            example=r.get("feedback", {}).get("counterexample"),
            rejected=r.get("rejections"),
        )
        for r in reversed(prior)
    ]
    prompt["context"] = (
        "Failed trials on this same input. Explain any residual difference by tracing the expressions. Simplify unnecessary operations. Rebuild from ORIGINAL. "
        + base.brief(evidence, 750)
        + "\n"
        + prompt["context"]
    )
    prompt["context"] = prompt["context"].encode()[:5100].decode(errors="ignore")
    answer, error, turn = await ask(prompt)
    row = dict(answer=answer, turn=turn, error=error, executed=False, rejections=[])
    rows.append(row)
    if not answer:
        return rows, None, info
    groups = [[answer[k]] for k in ("fix", "alternative", "guard")]
    if answer["mode"] == "pair":
        groups = [groups[0] + groups[1], groups[2]]
        # A duplicate proposal supplies no second function. Keep only a previously
        # validated partner, never guess between competing substitutions.
        previous = last.get("selected", [])
        if answer["fix"] == answer["alternative"] and len(previous) == 2:
            other = [item for item in previous if item["at"][0] != answer["fix"]["at"][0]]
            if len(other) == 1:
                groups.insert(1, [answer["fix"], other[0]])
    for group in groups:
        try:
            parts = [engine.normalize(item, points) for item in group]
            candidate = base.compile_group(repo, hit, sources, profile, parts)
            check(search.fragments.identity(candidate) not in excluded, "policy", "excluded_ast")
        except EditError as exc:
            row["rejections"].append([exc.layer, exc.code])
            continue
        if answer["mode"] == "pair" and len(group) == 2 and group[1] != answer["alternative"]:
            row["retained"] = group[1]["at"]
        row.update(engine.attempt(repo, ticket, hit, candidate, parts, trace, prior))
        return rows, candidate if not row["error"] else None, info
    row["error"] = "static_rejection"
    return rows, None, info
