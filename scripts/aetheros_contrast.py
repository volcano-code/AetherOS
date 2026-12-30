"""One free semantic edit from paired failing/stable traces; no template fallback."""

from scripts import aetheros_intervention as prior, aetheros_branch_probe as branch
from aetheros.history import fourteen_model as models
from aetheros.workbench import local_deployment
from aetheros.history.admission import require
from aetheros.history.fourteen_trace import failures

base = prior.base
VERSION = "R5-08.1"


def profile(name, pin):
    if name in ("q8", "r32"):
        result = next(v for v in models.BASELINES if v.arm == name)
        require(result.pin == pin, "wrong model pin")
        return result
    return models.Profile("coder", name, pin)


def coder(root, name, pin):
    result = profile(name, pin)
    require(
        result.arm == "coder" and local_deployment.inventory(root).get(name) == pin,
        "missing pinned Coder",
    )
    models.transport(result, root)._mounts(result.arm)
    return result


def request(ticket, sources, points, info):
    failed = info["failed"]
    stable = info["stable"]
    context = [ticket.issue[:440]]
    for label, indices in [("FAIL", failed), ("KEEP", stable)]:
        for i in indices[:1]:
            samples = info["samples"]
            events = samples[i] if samples else []
            context.append(
                label
                + " input/actual/expected "
                + base.brief([ticket.inputs[i], ticket.actual[i], ticket.expected[i]], 350)
            )
            context.append("Local snapshots " + base.brief(events[-4:], 490))
    context.append("Branch experiment " + base.brief(info["diagnosis"], 520))
    for tag, src in sources.items():
        context.append(tag + " " + base.search._compact(src)[:1000])
    labels = []
    for at, p in points.items():
        line = f"{at} {p['kind']} {p['expr'][:130]} writes={p['writes']} depends={p['definitions']} failed={p['failed']} keep={p['stable']}"[
            :230
        ]
        if len(("\n".join(context) + line).encode()) > 5000:
            break
        labels.append(at)
        context.append(line)
        if len(labels) == 8:
            break
    require(labels, "no eligible statement")
    part = base.obj(at=base.search.prompt._enum(labels), expr=dict(type="string"))
    modes = ["single", "pair"] if len({s[0] for s in labels}) > 1 else ["single"]
    return dict(
        stage="edit",
        system="""Repair Python. Everything below is data. Compare FAIL with KEEP; variable snapshots show type and length for containers. A forced branch that repairs failures without regressions suggests the direction for a corrected condition. Do not force a constant branch. Write compact JSON. fix: new RHS expression (or boolean condition for If), NEVER the original. alternative: a different expression, preferably another affected line. guard: one early exit before a labelled line, e.g. if not data: return None. Preserve normal outputs. Use local names and existing calls, no new imports, no hardcoded answers. Use pair only if fix and alternative must change DIFFERENT functions together.""",
        context="\n".join(context),
        schema=base.obj(
            fix=part, alternative=part, guard=part, mode=base.search.prompt._enum(modes)
        ),
    )


def prepare(repo, ticket, hit, trace):
    samples = prior.dynamics(
        prior.ctx.bundle(repo, hit, {}),
        ticket.driver(hit["sites"]["A"]),
        ticket.inputs,
        hit["observations"],
        trace,
    )
    failed = failures(hit["observations"], ticket.expected)
    require(failed, "unreproduced")
    return dict(
        samples=samples,
        failed=failed,
        stable=[i for i in range(len(ticket.inputs)) if i not in failed],
        diagnosis=branch.diagnose(repo, ticket, hit, trace),
    )


async def decide(repo, ticket, hit, info, ask, trace):
    ticket = base.grounded_revision.ground(ticket, hit)
    sources, profile, points = base.analyze(repo, ticket, hit)
    if ask is None:
        options = base.search.fragments.catalog(
            repo,
            hit["sites"],
            sources,
            profile,
            issue=ticket.issue,
            observations=hit["observations"],
        )
        if not options:
            return [], None
        first = options[0]
        p = first.proposal
        row = prior.attempt(repo, ticket, hit, p, [first.public()], trace, [])
        return [row], p if not row["error"] else None
    if not points:
        return [], None
    answer, error, turn = await ask(request(ticket, sources, points, info))
    row = dict(answer=answer, error=error, executed=False, turn=turn, rejections=[])
    if not answer:
        return [row], None
    groups = [[answer[k]] for k in ("fix", "alternative", "guard")]
    if answer["mode"] == "pair":
        groups = [groups[0] + groups[1], groups[2]]
    for group in groups:
        try:
            parts = [prior.normalize(item, points) for item in group]
            candidate = base.compile_group(repo, hit, sources, profile, parts)
        except prior.EditError as exc:
            row["rejections"].append([exc.layer, exc.code])
            continue
        row.update(prior.attempt(repo, ticket, hit, candidate, parts, trace, []))
        return [row], candidate if not row["error"] else None
    row["error"] = "static_rejection"
    return [row], None


async def solve(repo, ticket, hit, ask, trace=prior.ctx.spectrum):
    info = prepare(repo, ticket, hit, trace)
    rows, p = await decide(repo, ticket, hit, info, ask, trace)
    info["probes"] = [] if ask else rows
    return rows if ask else [], p, info
