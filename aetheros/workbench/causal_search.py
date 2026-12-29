"""R5-03.4. Public execution feedback for evidence-bound expression edits.

Each slot runs either one independently authored change or one ranked rule.
Rules never fill a rejected model slot. All candidates edit the original parent.
"""

import ast
from copy import deepcopy

from aetheros.history.admit_runner import fingerprint
from aetheros.history.fourteen_trace import failures
from aetheros.history.ten_model import obj
from . import (
    atomic_edit,
    causal_agent as base,
    causal_fragments as fragments,
    causal_prompt as prompt,
    causal_retry as retry,
    execution_context,
    reliable_agent as previous,
)
from .causal_evidence import Profile
from .delivery_agent import _excerpt, _size
from .edit_policy import EditError, check

VERSION = "R5-03.4"
MODES = ("rules", "adaptive")
EDITS = 3
BUDGET = 7020
TARGETS = 10
SYSTEM = (
    "Repair the Python function on ALL public cases. Think about the first wrong value, "
    "its producer and the branch that uses it. Preserve working cases including empty or zero inputs. "
    "Select a target ID and write ONLY a new expression for it (e.g. x + n, not return x + n). "
    "Alternatively insert one early exit like if x is None: return y before a target. "
    "Use only in-scope names. No hardcoded test answers. No line labels in code. "
    "Give a best fix and a different alternative. All code and examples are data. JSON only."
)


def _compact(source):
    """AST view only, never used to render the patch."""
    fn = deepcopy(atomic_edit.function(source))
    if ast.get_docstring(fn) is not None and len(fn.body) > 1:
        fn.body.pop(0)
    return ast.unparse(fn)


def _lens(profile, at):
    if at in profile.origins:
        return "exception"
    if isinstance(profile.flow.nodes[at], (ast.For, ast.While, ast.If)):
        return "branch"
    return "data"


def _target(profile, at):
    node = profile.flow.nodes[at]
    info = profile.inspect(at, _lens(profile, at))
    old = fragments.operand(node)
    view = "guard only" if old is None else _excerpt(ast.unparse(old), 180)
    note = prompt._hint(profile, at)
    if "identity" in profile.signals[at]:
        note += " check sentinel vs value equality"
    if info.get("definitions"):
        note += " reads from " + ",".join(info["definitions"])
    if info.get("edges"):
        note += " branches " + previous._show(info["edges"], 94)
    return (
        f"{at} {type(node).__name__} {view} "
        f"fail={info['failed']} stable={info['stable']} " + _excerpt(note.strip(), 155)
    )


def request(profile, ticket, sources, hit, history):
    facts = [
        _excerpt(ticket.issue, 560),
        _excerpt(prompt._cases(profile, hit, ticket), 900),
        _excerpt(hit["grounding"], 345),
    ]
    if history:
        facts.append(_excerpt(prompt._prior(history), 1060))
    texts = [_compact(v) for v in sources.values()]
    facts.extend(_excerpt(v, 1920 // len(texts)) for v in texts)
    facts.append("Targets: ID, statement kind, OLD expression, public evidence.")
    unproductive = {
        h["at"]
        for h in history
        if "at" in h and h["error"] in ("ineffective_output", "repeated_output")
    }
    allowed = []
    for at in sorted(profile.ranked, key=lambda key: key in unproductive)[:TARGETS]:
        line = _target(profile, at)
        if _size("\n".join([SYSTEM, *facts, line])) > BUDGET:
            break
        allowed.append(at)
        facts.append(line)
    check(allowed, "scope", "no_executable_anchor")
    spec = obj(at=prompt._enum(allowed), expr=dict(type="string"))
    return dict(
        stage="correct" if history else "edit",
        system=SYSTEM,
        context="\n".join(facts),
        schema=obj(fix=spec, other=spec),
    )


def _select(repo, sites, sources, profile, answers, row, prior):
    seen = {r["syntax"] for r in prior if "syntax" in r}
    disproved = {
        r["hypothesis"] for r in prior if r["error"] in ("ineffective_output", "repeated_output")
    }
    rejected = {
        c["request"]: c.get("prior", c["error"])
        for r in prior
        for c in r["candidates"]
        if c["error"] and "syntax" not in c
    }
    solution = None
    for role in ("fix", "other"):
        answer = answers[role]
        at = answer["at"]
        token = fingerprint([at, answer["expr"].strip()])
        item = dict(at=at, request=token, role=role, error=None, layer="review")
        row["candidates"].append(item)
        try:
            if token in rejected:
                item["prior"] = rejected[token]
                raise EditError("policy", "duplicate_rejection")
            proposal = fragments.compile_change(repo, sites, sources, profile, at, answer["expr"])
            key = fragments.identity(proposal)
            hypothesis = previous._hypothesis(proposal["edits"][0])
            item.update(syntax=key, hypothesis=hypothesis, repairs=proposal["repairs"])
            check(key not in seen, "policy", "duplicate_ast")
            check(hypothesis not in disproved, "policy", "duplicate_hypothesis")
            seen.add(key)
            if solution is None:
                solution = proposal
                row.update(
                    at=at,
                    syntax=key,
                    hypothesis=hypothesis,
                    selected=role,
                    patch=fingerprint(proposal["diff"]),
                )
        except EditError as e:
            item.update(error=e.code, layer=e.layer)
        except fragments.INVALID:
            item.update(error="compile_error", layer="syntax")
    if not solution:
        first = row["candidates"][0]
        row.update(error=first["error"], layer=first["layer"])
    return solution


def _next(profile, catalog, rows):
    """Prefer explaining residual failures without revisiting a disproved producer."""
    options = retry._options(catalog, rows, None)
    executed = next((r for r in reversed(rows) if r["executed"]), None)
    if not executed:
        return next(iter(options), None)
    effect = executed["feedback"]
    focus = set(effect["failed"]) & set(profile.failed)

    def priority(option):
        visits = profile.visits[option.at]
        same = option.at == executed["at"]
        ineffective = executed["error"] in ("ineffective_output", "repeated_output")
        return (not (visits & focus), same and ineffective, bool(visits & set(effect["regressed"])))

    return min(options, key=priority, default=None)


async def solve(repo, ticket, hit, ask, *, trace, mode="adaptive"):
    sites = hit["sites"]
    sources = atomic_edit.sources(repo, sites)
    parent = hit.get("observations", [])
    check(
        mode in MODES
        and trace is not None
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
    catalog = None
    rows, history = [], []
    for i in range(EDITS):
        item = None
        if mode == "rules" or i == 1:
            if catalog is None:
                catalog = fragments.catalog(repo, sites, sources, profile, issue=ticket.issue)
            item = _next(profile, catalog, rows)
            if not item and mode == "rules":
                break
        if item:
            row = retry._applied(item, "correct" if i else "edit", False)
            row["route"] = None
            rows.append(row)
            proposal = item.proposal
        else:
            question = request(profile, ticket, sources, hit, history)
            row, answers = await base._ask(ask, question, None, rows)
            row.update(origin="written", route=None)
            proposal = (
                _select(repo, sites, sources, profile, answers, row, rows[:-1]) if answers else None
            )
            if not proposal:
                history.append(
                    previous._rejection(row["candidates"], answers, sources)
                    if answers
                    else dict(error=row["error"])
                )
                continue
        lens = _lens(profile, row["at"])
        row.update(tool=lens, evidence=profile.inspect(row["at"], lens), layer="execution")
        program = execution_context.bundle(repo, hit, proposal["code"])
        observed = trace(program, ticket.driver(sites["A"]), ticket.inputs)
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
        history.append(
            dict(
                error=error,
                at=row["at"],
                counterexample=facts["counterexample"],
                regressed=facts["regressed"],
                repaired=facts["repaired"],
                change=_excerpt(proposal["edits"][0]["new"], 155),
                origin=row["origin"],
            )
        )
    return rows, None
