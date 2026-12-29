"""Bounded branch interventions. Probe code runs only in the isolated public runner.

Counterfactuals never contain edits or diffs. Every proposed change starts from
the original source and must be executed again, even after a perfect probe.
"""

import ast
from copy import deepcopy
import re

from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint
from aetheros.history.fourteen_trace import failures
from . import atomic_edit as edit, causal_fragments as fragments, execution_context, reliable_agent
from .causal_evidence import Profile
from .edit_policy import EditError, _globals

LIMIT = 2
SIMPLE = (
    ast.Name,
    ast.Load,
    ast.Constant,
    ast.UnaryOp,
    ast.Not,
    ast.BoolOp,
    ast.Or,
    ast.And,
    ast.Compare,
    ast.cmpop,
)


def _candidates(profile, parent):
    """Only intervene on a top-level pure predicate with conflicting paths."""
    fn = profile.flow.functions["A"]
    if not profile.stable or any(
        isinstance(n, (ast.Global, ast.Nonlocal, ast.Delete, ast.With, ast.NamedExpr))
        or isinstance(n, (ast.Attribute, ast.Subscript))
        and isinstance(n.ctx, ast.Store)
        for n in ast.walk(fn)
    ):
        return
    for at in profile.ranked:
        n = profile.flow.nodes[at]
        if (
            not isinstance(n, ast.If)
            or n not in fn.body
            or at in profile.repeated
            or n.test.end_lineno != n.lineno
            or n.body[0].lineno == n.lineno
            or any(not isinstance(v, SIMPLE) for v in ast.walk(n.test))
            or any(
                isinstance(
                    v,
                    (ast.Raise, ast.Assert, ast.Try, ast.For, ast.While, ast.Yield, ast.YieldFrom),
                )
                for v in ast.walk(n)
            )
        ):
            continue
        yes, no = (set(profile.edges[at].get(key, ())) for key in ("true", "false"))
        if n is fn.body[-1]:
            # Implicit None can produce a return on the test itself, no next
            # line to map to the false edge. Do not infer it from None alone.
            for i, obs in enumerate(parent):
                if (
                    obs["value"] == ["value", None]
                    and i in profile.visits[at]
                    and i not in yes
                    and all(step[0] == n.lineno for step in obs["events"][-2:])
                    and [step[1] for step in obs["events"][-2:]] in (["line"], ["line", "return"])
                ):
                    no.add(i)
        for target, old, other in ((False, yes, no), (True, no, yes)):
            if set(profile.failed) <= old - other and set(profile.stable) <= other - old:
                yield at, n, target
                break
        else:
            # A mixed split needs the effect on both paths. Observing each
            # input on the opposite path does not imply a patch of "not test".
            if (
                yes
                and no
                and yes.isdisjoint(no)
                and (set(profile.failed) | set(profile.stable)) <= yes | no
            ):
                yield at, n, None


def _experiment(sources, at, node, target):
    """Evaluate the predicate in place, changing only the selected exit."""
    old = edit.function(sources["A"])
    stmt = next(n for n in old.body if n.lineno == node.lineno)
    if target is None:
        stmt.test = ast.UnaryOp(op=ast.Not(), operand=stmt.test)
    else:
        op = ast.Or if target else ast.And
        stmt.test = ast.BoolOp(op=op(), values=[stmt.test, ast.Constant(value=target)])
    text = ast.unparse(stmt.test)
    modified = edit._edits(sources, [dict(at=at, op="header", new="if " + text + ":")])
    check = edit.function(modified["A"])
    require(ast.dump(check) == ast.dump(old), "diagnostic scope changed")
    return modified


def _new_error(profile, observed, feedback):
    if feedback["regressed"] or set(feedback["exceptions"]) != set(profile.failed):
        return None
    failures_at = set()
    for i in profile.failed:
        obs = observed[i]
        if obs["value"] != ["error", "TypeError"]:
            return None
        markers = [
            n for n, event, tag in obs["events"] if event == "exception" and tag == "TypeError"
        ]
        if len(markers) != 1:
            return None
        at = profile.flow.site(markers[0])
        if not at or i in profile.visits[at]:
            return None
        failures_at.add(at)
    return failures_at.pop() if len(failures_at) == 1 else None


def _premature(fn, node, fact, ticket):
    """Remove a no-value platform gate only on a demonstrated classification path."""
    if (
        fact["failed"]
        or fact["force"] is not False
        or node.orelse
        or any(
            isinstance(n, ast.arg) and isinstance(node.test, ast.Name) and n.arg == node.test.id
            for n in ast.walk(fn.args)
        )
        or len(node.body) != 1
        or not isinstance(node.body[0], ast.Return)
        or node.body[0].value is not None
        or not isinstance(node.test, ast.Name)
        or not node.test.id.isupper()
        or not isinstance(fn.body[-1], ast.Return)
        or fn.body[-1].value is None
        or not all(kind == "value" and type(value) is bool for kind, value in ticket.expected)
        or not all(ticket.actual[i] == ["value", None] for i in fact["repaired"])
    ):
        return
    # A public classification can be extended only across pure local logic.
    # Do not strip guards on side effects, exception handling or validation.
    for n in ast.walk(fn):
        if isinstance(
            n,
            (
                ast.Raise,
                ast.Assert,
                ast.Try,
                ast.Import,
                ast.ImportFrom,
                ast.AugAssign,
                ast.Yield,
                ast.YieldFrom,
            ),
        ):
            return
        if isinstance(n, ast.Call):
            if isinstance(n.func, ast.Name) and n.func.id in ("isinstance", "len", "issubclass"):
                continue
            if isinstance(n.func, ast.Attribute) and n.func.attr in (
                "startswith",
                "endswith",
                "isalpha",
                "isdigit",
            ):
                continue
            return
    return "premature_return", dict(op="delete", at=fact["at"], new="")


def _numeric_updates(fn, node, site, call, name, at, source):
    """The first operand gates the feature. Only the conversion defaults None.

    A number equal to 0 is valid input. A truth test on that number would
    still skip the conversion even after adding a default for None.
    """
    if site is not node.body[-1] or site.lineno != site.end_lineno:
        return
    if any(
        isinstance(
            x,
            (
                ast.Call,
                ast.Return,
                ast.Expr,
                ast.Try,
                ast.AugAssign,
                ast.Delete,
                ast.Assert,
                ast.Yield,
                ast.Import,
                ast.ImportFrom,
                ast.With,
                ast.For,
                ast.While,
                ast.Raise,
            ),
        )
        for stmt in node.body[:-1]
        for x in ast.walk(stmt)
    ):
        return
    rows = source.splitlines()
    if "#" in rows[node.lineno - 1] or "#" in rows[site.lineno - 1]:
        return
    parameter = call.args[0]
    test = ast.parse(f"0 if {name} is None else {name}", mode="eval").body
    changed = deepcopy(site, {id(parameter): test})
    edits = [
        dict(at=at, op="header", new="if " + ast.unparse(node.test.values[0]) + ":"),
        dict(at=f"A:{site.lineno}", op="replace", new=ast.unparse(changed)),
    ]
    verified = edit.function(edit._edits({"A": source}, edits)["A"])
    expected = deepcopy(fn, {id(node.test): node.test.values[0], id(site): changed})
    require(ast.dump(expected) == ast.dump(verified), "linked default changed other statements")
    return "numeric_default", edits


def _number(profile, node, fact, ticket, module, source, legacy):
    """Only a new, unambiguous conversion failure can justify defaulting an argument."""
    fn = profile.flow.functions["A"]
    pred = node.test
    failed_at = fact.get("new_error_at")
    if (
        not failed_at
        or node.orelse
        or not fact["force"]
        or node is not fn.body[-1]
        or not isinstance(pred, ast.BoolOp)
        or not isinstance(pred.op, ast.And)
        or len(pred.values) != 2
        or not all(isinstance(n, ast.Name) for n in pred.values)
        or not re.search(r"\b(?:implicit|default|missing|absent|omitted)\b", ticket.issue, re.I)
        or not re.search(r"\b(?:zero|0)\b", ticket.issue, re.I)
    ):
        return
    name = pred.values[1].id
    params = [p.arg for p in fn.args.posonlyargs + fn.args.args]
    if (
        name not in params
        or name == pred.values[0].id
        or ticket.adapter.strip() != "return ENTRY(*x)"
        or any(
            isinstance(v, ast.Name) and v.id == name and isinstance(v.ctx, ast.Store)
            for v in ast.walk(fn)
        )
    ):
        return
    i = params.index(name)
    if (
        any(i >= len(args) for args in ticket.inputs)
        or not all(ticket.inputs[k][i] is None for k in profile.failed)
        or not all(
            isinstance(ticket.inputs[k][i], str) and ticket.inputs[k][i].isdecimal()
            for k in profile.stable
        )
    ):
        return
    site = profile.flow.nodes[failed_at]
    # One unshadowed conversion and no other reads of that argument on the new path.
    calls = [n for n in ast.walk(site) if isinstance(n, ast.Call)]
    reads = [n for n in ast.walk(node) if isinstance(n, ast.Name) and n.id == name]
    if (
        not isinstance(site, ast.Return)
        or site not in node.body
        or len(calls) != 1
        or len(reads) != 2
        or not isinstance(calls[0].func, ast.Name)
        or calls[0].func.id not in ("int", "float")
        or calls[0].func.id in _globals(module) | set(params)
        or any(
            isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n.id == calls[0].func.id
            for n in ast.walk(fn)
        )
        or len(calls[0].args) != 1
        or calls[0].keywords
        or calls[0].args[0] not in reads
    ):
        return
    if not legacy:
        return _numeric_updates(fn, node, site, calls[0], name, fact["at"], source)
    # Keep the earlier public pass and its failure on integer zero replayable.
    return "numeric_default", dict(
        op="before", at=fact["at"], new=f'if {name} is None:\n    {name} = "0"'
    )


def _proposal(repo, sites, profile, node, fact, ticket, sources, legacy):
    fn = profile.flow.functions["A"]
    module = edit.parse(repo.files[sites["A"]["path"]].decode())
    option = _premature(fn, node, fact, ticket) or _number(
        profile, node, fact, ticket, module, sources["A"], legacy
    )
    if not option:
        return
    kind, change = option
    edits = change if isinstance(change, list) else [change]
    code, modules, diff = edit.render(repo, sites, edits)
    proposal = dict(code=code, modules=modules, diff=diff, edits=edits, repairs=[])
    fragments.preserve_callbacks(profile, proposal)
    return dict(kind=kind, at=fact["at"], probe=fingerprint(fact), proposal=proposal)


def inspect(repo, ticket, hit, trace, *, legacy=False):
    """Run at most two counterfactuals, reporting both helpful and harmful effects."""
    parent = hit["observations"]
    require(
        reliable_agent._confirmed(parent, len(ticket.inputs))
        and len(ticket.actual) == len(parent) == len(ticket.expected)
        and not failures(parent, ticket.actual)
        and failures(parent, ticket.expected),
        "unverified public parent",
    )
    sources = edit.sources(repo, hit["sites"])
    profile = Profile(sources, parent, ticket.expected, ticket.issue)
    facts, options = [], []
    for at, node, target in _candidates(profile, parent):
        if len(facts) >= LIMIT:
            break
        try:
            modified = _experiment(sources, at, node, target)
        except (EditError, *fragments.INVALID):
            continue
        program = execution_context.bundle(repo, hit, modified)
        result = trace(program, ticket.driver(hit["sites"]["A"]), ticket.inputs)
        fact = dict(
            at=at,
            force=target,
            experiment=fingerprint(program),
            syntax=fragments.identity({"code": modified}),
            status="inconclusive",
        )
        facts.append(fact)
        if not reliable_agent._confirmed(result, len(parent)):
            return facts, []
        _, feedback = reliable_agent._diagnose(ticket, parent, result, [])
        fact.update(
            status="measured", **{k: v for k, v in feedback.items() if k != "counterexample"}
        )
        at_error = _new_error(profile, result, feedback)
        if at_error:
            fact["new_error_at"] = at_error
        try:
            candidate = _proposal(repo, hit["sites"], profile, node, fact, ticket, sources, legacy)
        except (EditError, *fragments.INVALID):
            continue
        if candidate:
            options.append(candidate)
    return facts, options
