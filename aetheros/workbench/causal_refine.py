"""One bounded review of the public evidence, with no further model calls.

All changes start from the immutable parent. The order is deliberately fixed:
first recover an unchanged answer if availability can be proven, then refine
a partial guard, then follow the dynamic source of an invalid index.
"""

import ast
from copy import deepcopy
import json
import math

from aetheros.history.admit_runner import fingerprint
from . import (
    atomic_edit as atom,
    causal_closure,
    causal_evidence as evidence,
    causal_fragments as fragments,
    causal_inspector,
    causal_investigate as investigate,
    causal_proof,
    execution_context,
    reliable_agent as reliable,
)
from .edit_policy import check

VERSION = "R5-03.6"
TIGHTEN = {ast.LtE: ast.Lt, ast.GtE: ast.Gt}


def render(repo, sites, row, edits):
    if row.get("kind") == "normal_assignment":
        return causal_proof.render(repo, sites, edits)
    return investigate.render(repo, sites, row, edits)


def _answers(row):
    """Only a request digest bound to this exact model text can be reopened."""
    turn = row.get("turn")
    if (
        not turn
        or turn.get("finish") != "stop"
        or row.get("origin") != "written"
        or row.get("continued")
        or row.get("stage") not in ("edit", "correct")
    ):
        return
    try:
        raw = json.loads(turn["response"])
    except fragments.INVALID:
        return
    if not isinstance(raw, dict) or set(raw) != {"fix", "other"}:
        return
    for c in row["candidates"]:
        choice = raw.get(c["role"])
        if not isinstance(choice, dict) or set(choice) != {"at", "expr"}:
            continue
        at, text = choice["at"], choice["expr"]
        if (
            isinstance(at, str)
            and isinstance(text, str)
            and at == c["at"]
            and fingerprint([at, text.strip()]) == c["request"]
        ):
            yield c, text


def _threshold(before, candidate):
    """Infer a single stricter endpoint, without inventing a new literal."""
    for guard in (before, candidate):
        check(
            isinstance(guard, ast.If)
            and not guard.orelse
            and len(guard.body) == 1
            and isinstance(guard.body[0], ast.Raise)
            and guard.body[0].cause is None
            and isinstance(guard.body[0].exc, ast.Call)
            and isinstance(guard.body[0].exc.func, ast.Name),
            "scope",
            "not_guard",
        )
    old, new = before.body[0].exc, candidate.body[0].exc
    error = old.func.id
    check(
        error == new.func.id
        and error in {"TypeError", "ValueError", "IndexError", "OverflowError"},
        "scope",
        "changed_exception",
    )
    # Permit a changed text message, never an extra effect in its construction.
    check(
        all(
            isinstance(n, (ast.Call, ast.Name, ast.Load, ast.Constant, ast.Mod, ast.BinOp))
            and (not isinstance(n, ast.Call) or n is msg)
            for msg in (old, new)
            for n in ast.walk(msg)
        ),
        "scope",
        "changed_exception",
    )

    def bounds(guard):
        test = guard.test
        check(
            isinstance(test, ast.UnaryOp)
            and isinstance(test.op, ast.Not)
            and isinstance(test.operand, ast.Compare),
            "scope",
            "not_range",
        )
        return test.operand

    a, b = bounds(before), bounds(candidate)
    check(
        len(a.ops) == len(b.ops)
        and 1 <= len(a.ops) <= 2
        and list(map(type, a.ops)) == list(map(type, b.ops)),
        "scope",
        "changed_operator",
    )
    left, right = [a.left, *a.comparators], [b.left, *b.comparators]
    different = [i for i, (x, y) in enumerate(zip(left, right)) if ast.dump(x) != ast.dump(y)]
    check(len(different) == 1 and different[0] in (0, len(b.ops)), "scope", "multiple_bounds")
    pos = different[0]
    check(
        all(
            isinstance(n, ast.Name)
            or isinstance(n, ast.Constant)
            and type(n.value) in (float, int)
            and math.isfinite(n.value)
            for n in left + right
        )
        and isinstance(left[pos], ast.Constant)
        and isinstance(right[pos], ast.Constant)
        and isinstance(right[1 if pos == 0 else pos - 1], ast.Name),
        "scope",
        "not_numeric",
    )
    j = 0 if pos == 0 else pos - 1
    op = type(b.ops[j])
    check(op in TIGHTEN, "scope", "strict")
    new_bound = right[pos].value
    check(
        (new_bound > left[pos].value) == ((pos == 0) == (op is ast.LtE))
        and new_bound != left[pos].value,
        "scope",
        "not_tighter",
    )
    b.ops[j] = TIGHTEN[op]()
    return new_bound, error


def _boundary(repo, ticket, hit, sources, profile, row, choice, text):
    at = choice["at"]
    sites = hit["sites"]
    prior = fragments.compile_change(repo, sites, sources, profile, at, text)
    check(
        fragments.identity(prior) == row.get("syntax")
        and fingerprint(prior["diff"]) == row.get("patch")
        and reliable._confirmed(row["observed"], len(ticket.inputs)),
        "scope",
        "changed_answer",
    )
    _, feedback = reliable._diagnose(ticket, hit["observations"], row["observed"], [])
    check(
        fingerprint(feedback) == fingerprint(row["feedback"])
        and feedback["failed"]
        and feedback["repaired"]
        and not feedback["regressed"],
        "scope",
        "no_progress",
    )
    # If the previous proposal added a stricter copy of the guard, merge
    # it back into the original branch instead of retaining duplicate raises.
    (edit,) = prior["edits"]
    check(edit["op"] == "before" and edit["at"] == at, "scope", "not_insertion")
    (guard,) = ast.parse(edit["new"]).body
    old = profile.flow.nodes[at]
    bound, error = _threshold(old, guard)
    check(
        all(
            ticket.expected[i] == ["error", error]
            and any(type(x) in (int, float) and x == bound for x in ticket.inputs[i])
            and any(e[:2] == [old.lineno, "line"] for e in row["observed"][i]["events"])
            for i in feedback["failed"]
        ),
        "scope",
        "unrelated_failure",
    )
    tag = at.split(":")[0]
    check(
        not any("#" in s for s in sources[tag].splitlines()[old.lineno - 1 : old.end_lineno]),
        "scope",
        "preserve_comment",
    )
    edits = [dict(at=at, op="replace", new=ast.unparse(guard))]
    code, modules, diff = investigate.causal_boundaries.render(repo, sites, edits)
    expected = deepcopy(profile.flow.functions[tag], {id(old): guard})
    check(ast.dump(expected) == ast.dump(atom.function(code[tag])), "scope", "guard_drift")
    proposal = dict(edits=edits, code=code, modules=modules, diff=diff)
    fragments.preserve_callbacks(profile, proposal)
    return proposal


def _index_origin(profile, obs):
    if obs["value"] != ["error", "TypeError"] or not obs.get("frames"):
        return
    points = evidence._path(profile.flow, obs)
    if not points or points[-1][1] != "TypeError":
        return
    use = points[-1][0]
    line, types = obs["frames"][-1]
    if profile.flow.site(line) != use:
        return
    # Ambiguous subscriptions, custom containers and operator expressions
    # are not evidence for a primitive integer index.
    parts = [p for p in evidence._parts(profile.flow.nodes[use]) if isinstance(p, ast.Subscript)]
    if len(parts) != 1:
        return
    sub = parts[0]
    if not isinstance(sub.value, ast.Name) or types.get(sub.value.id) not in {
        "list",
        "str",
        "tuple",
        "bytes",
        "bytearray",
    }:
        return
    bounds = [sub.slice]
    if isinstance(sub.slice, ast.Slice):
        bounds = [x for x in (sub.slice.lower, sub.slice.upper, sub.slice.step) if x is not None]
    if len(bounds) != 1:
        return
    bound = bounds[0]
    if isinstance(bound, ast.UnaryOp) and isinstance(bound.op, ast.USub):
        bound = bound.operand
    if not isinstance(bound, ast.Name) or types.get(bound.id) != "float":
        return
    back = causal_inspector.back_links(profile, points)[-1]
    writes = [points[w["index"]][0] for w in back["writes"] if bound.id in w["names"]]
    if len(writes) != 1 or writes[0] not in profile.ranked:
        return
    producer = profile.flow.nodes[writes[0]]
    if not (
        isinstance(producer, ast.Assign)
        and len(producer.targets) == 1
        and isinstance(producer.targets[0], ast.Name)
        and producer.targets[0].id == bound.id
    ):
        return
    value = producer.value
    if (
        isinstance(value, ast.BinOp)
        and isinstance(value.op, ast.Div)
        and isinstance(value.left, ast.Name)
        and types.get(value.left.id) == "int"
        and isinstance(value.right, ast.Constant)
        and type(value.right.value) is int
        and value.right.value > 0
    ):
        return writes[0], use


def _candidates(repo, ticket, hit, sources, profile, prior):
    for i, row in enumerate(prior, 1):
        if row["status"] != "rejected":
            continue
        for choice, text in _answers(row):
            if choice.get("error") != "unbound_local":
                continue
            try:
                proposal = fragments.compile_change(
                    repo,
                    hit["sites"],
                    sources,
                    profile,
                    choice["at"],
                    text,
                    render=causal_proof.build,
                )
            except fragments.INVALID:
                continue
            yield "normal_assignment", dict(step=i, role=choice["role"]), proposal

    for i, row in enumerate(prior, 1):
        if not row.get("executed") or row["status"] != "failed":
            continue
        for choice, text in _answers(row):
            if choice["role"] != row["selected"]:
                continue
            try:
                proposal = _boundary(repo, ticket, hit, sources, profile, row, choice, text)
            except fragments.INVALID:
                continue
            yield "boundary", dict(step=i, role=choice["role"]), proposal

    origins = {_index_origin(profile, hit["observations"][i]) for i in profile.failed}
    if len(origins) == 1 and None not in origins:
        source, use = origins.pop()
        expression = deepcopy(profile.flow.nodes[source].value)
        expression.op = ast.FloorDiv()
        try:
            proposal = fragments.compile_change(
                repo, hit["sites"], sources, profile, source, ast.unparse(expression)
            )
        except fragments.INVALID:
            return
        yield "index_type", dict(use=use), proposal


def revise(repo, ticket, hit, prior, diagnosis, *, trace):
    """Spend at most one execution, never execute a diagnostic program."""
    probes = diagnosis.get("probes", [])
    if any(p["status"] != "measured" for p in probes) or any(
        r["status"] not in ("rejected", "failed") or r["stage"] == "refine" for r in prior
    ):
        return None, None
    sources = atom.sources(repo, hit["sites"])
    parent = hit["observations"]
    if causal_closure.focus(sources, parent) or not reliable._confirmed(parent, len(ticket.inputs)):
        return None, None
    profile = evidence.Profile(sources, parent, ticket.expected, ticket.issue)
    seen = {r.get("syntax") for r in [*prior, *probes]}
    prohibited = {p.get("experiment") for p in probes}
    for kind, basis, patch in _candidates(repo, ticket, hit, sources, profile, prior):
        identity = fragments.identity(patch)
        if identity in seen:
            continue
        program = execution_context.bundle(repo, hit, patch["code"])
        if fingerprint(program) in prohibited:
            continue
        row = dict(
            stage="refine",
            kind=kind,
            basis=basis,
            at=patch["edits"][0]["at"],
            syntax=identity,
            program=fingerprint(program),
            patch=fingerprint(patch["diff"]),
            turn=None,
            origin="written" if kind == "normal_assignment" else "rule",
            executed=False,
            status="inconclusive",
            error="incomplete_execution",
        )
        observed = trace(program, ticket.driver(hit["sites"]["A"]), ticket.inputs)
        if not reliable._confirmed(observed, len(parent)):
            return row, None
        error, feedback = reliable._diagnose(ticket, parent, observed, prior)
        row.update(
            status="failed" if error else "public_pass",
            executed=True,
            error=error,
            feedback=feedback,
            observed=observed,
        )
        return row, None if error else patch
    return None, None
