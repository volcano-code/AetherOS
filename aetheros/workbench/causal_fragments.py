"""One grounded edit per proposal. Preserve the statement, suites and UTF-8 offsets."""

import ast
from collections import Counter
from copy import deepcopy
from io import StringIO
import re
from textwrap import dedent
import tokenize

from . import (
    causal_actions as actions,
    causal_boundaries as bounds,
    causal_edit,
    reliable_agent,
    reliable_edit,
)
from .edit_policy import EditError, check

LIMIT = 12
INVALID = (
    ValueError,
    TypeError,
    SyntaxError,
    OverflowError,
    RecursionError,
    IndexError,
    KeyError,
    StopIteration,
    tokenize.TokenError,
)


def identity(proposal):
    return reliable_agent._syntax(proposal["code"])


def operand(node):
    if isinstance(node, (ast.If, ast.While)):
        return node.test
    if isinstance(node, ast.For):
        return node.iter
    if isinstance(node, (ast.Return, ast.Assign, ast.AnnAssign, ast.AugAssign)):
        return node.value
    if isinstance(node, ast.Expr) and isinstance(node.value, (ast.Yield, ast.YieldFrom)):
        return node.value.value
    return None


def _value(stmt, text):
    if (
        isinstance(stmt, (ast.If, ast.While))
        and text.startswith(("if ", "elif ", "while "))
        and text.endswith(":")
    ):
        name, text = text[:-1].split(" ", 1)
        check((name == "while") == isinstance(stmt, ast.While), "scope", "invalid_header")
    elif isinstance(stmt, ast.Return) and text.startswith("return "):
        text = text[7:]
    try:
        return ast.parse(text.strip(), mode="eval").body
    except SyntaxError:
        (statement,) = ast.parse(text).body
        check(
            isinstance(statement, (ast.Assign, ast.AnnAssign, ast.AugAssign))
            and type(statement) is type(stmt),
            "scope",
            "invalid_text",
        )
        copy = deepcopy(stmt)
        copy.value = statement.value
        check(ast.dump(copy) == ast.dump(statement), "scope", "predicate_drift")
        return statement.value


def _line(source, stmt, old, new):
    if isinstance(stmt, (ast.If, ast.While)):
        return ("if " if isinstance(stmt, ast.If) else "while ") + ast.unparse(new) + ":"
    if isinstance(stmt, ast.For):
        return "for " + ast.unparse(stmt.target) + " in " + ast.unparse(new) + ":"
    rows = source.split("\n")
    # Slice only at UTF-8 byte boundaries provided by the parser.
    before = rows[old.lineno - 1].encode()[: old.col_offset].decode()
    tail = rows[old.end_lineno - 1].encode()[old.end_col_offset :].decode()
    lines = (
        rows[stmt.lineno - 1 : old.lineno - 1]
        + [before + ast.unparse(new) + tail]
        + rows[old.end_lineno : stmt.end_lineno]
    )
    return dedent("\n".join(lines))


def _invokes(expr, name):
    """Require a direct callback or eager argument evaluation on each expression path."""
    if isinstance(expr, ast.IfExp):
        return _invokes(expr.body, name) and _invokes(expr.orelse, name)
    if isinstance(expr, ast.BoolOp):
        return _invokes(expr.values[0], name)
    if not isinstance(expr, ast.Call):
        return False
    if isinstance(expr.func, ast.Name) and (
        expr.func.id == name
        or expr.func.id in ("map", "filter")
        and expr.args
        and isinstance(expr.args[0], ast.Name)
        and expr.args[0].id == name
    ):
        return True
    return any(_invokes(arg, name) for arg in expr.args)


def _callbacks(fn):
    args = fn.args
    defaults = list(zip(reversed(args.posonlyargs + args.args), reversed(args.defaults)))
    defaults.extend(zip(args.kwonlyargs, args.kw_defaults))
    params = {
        param.arg for param, val in defaults if isinstance(val, ast.Constant) and val.value is None
    }
    result = Counter()
    if not params:
        return result
    for stmt in ast.walk(fn):
        if not isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.Return)):
            continue
        expr = stmt.value
        if not isinstance(expr, ast.IfExp):
            continue
        test = expr.test
        if (
            not isinstance(test, ast.Compare)
            or len(test.ops) != 1
            or not isinstance(test.ops[0], (ast.Is, ast.IsNot))
        ):
            continue
        var, null = test.left, test.comparators[0]
        if isinstance(var, ast.Constant):
            var, null = null, var
        if (
            isinstance(var, ast.Name)
            and var.id in params
            and isinstance(null, ast.Constant)
            and null.value is None
        ):
            supplied = expr.orelse if isinstance(test.ops[0], ast.Is) else expr.body
            if _invokes(supplied, var.id):
                result[var.id] += 1
    return result


def preserve_callbacks(profile, proposal):
    for tag, source in proposal["code"].items():
        required = _callbacks(profile.flow.functions[tag])
        if required:
            check(required <= _callbacks(ast.parse(source).body[0]), "policy", "lost_callback")


def compile_change(repo, sites, sources, profile, at, python, *, render=bounds.build):
    try:
        check(at in profile.ranked, "scope", "invalid_anchor")
        raw = python.strip()
        check(
            0 < len(raw.encode()) <= 520
            and "\n" not in raw
            and not reliable_edit.CONTAMINATION.search(raw)
            and all(
                tok.type != tokenize.COMMENT
                for tok in tokenize.generate_tokens(StringIO(raw).readline)
            ),
            "response",
            "invalid_text",
        )
        stmt = profile.flow.nodes[at]
        tag = at.split(":")[0]
        if raw.startswith("if ") and not raw.endswith(":"):
            return render(repo, sites, sources, dict(at=at, python=raw, op="before"))
        old = operand(stmt)
        check(old is not None, "scope", "invalid_anchor")
        new = _value(stmt, raw)
        check(
            not any(
                isinstance(n, (ast.NamedExpr, ast.Lambda, ast.Await, ast.Yield, ast.YieldFrom))
                for n in ast.walk(new)
            ),
            "policy",
            "protected_effect",
        )
        check(ast.dump(old) != ast.dump(new), "policy", "unchanged")
        reply = dict(at=at, python=_line(sources[tag], stmt, old, new))
        proposal = render(repo, sites, sources, reply)
        preserve_callbacks(profile, proposal)
        # Reject accidental changes to grouping, adjacent operands and control flow.
        fn = profile.flow.functions[tag]
        expected = deepcopy(fn, {id(old): new})
        check(
            ast.dump(expected) == ast.dump(ast.parse(proposal["code"][tag]).body[0]),
            "scope",
            "predicate_drift",
        )
        return proposal
    except EditError:
        raise
    except INVALID as exc:
        raise EditError("syntax", "compile_error") from exc


def _literal(node):
    return isinstance(node, ast.Constant) and type(node.value) in (int, str, bytes, float)


def _extra(profile, at):
    stmt = profile.flow.nodes[at]
    root = operand(stmt)
    if root is None:
        return
    # Equality is meaningful for values, not a substitute for a sentinel test.
    for item in ast.walk(root):
        if not isinstance(item, ast.Compare) or len(item.ops) != 1:
            continue
        op = item.ops[0]
        left, right = item.left, item.comparators[0]
        if isinstance(op, (ast.Is, ast.IsNot)) and (
            _literal(left)
            and isinstance(right, ast.Name)
            or _literal(right)
            and isinstance(left, ast.Name)
        ):
            change = ast.Eq() if isinstance(op, ast.Is) else ast.NotEq()
            yield (
                0,
                "value_comparison",
                ast.unparse(
                    deepcopy(
                        root, {id(item): ast.Compare(left=left, ops=[change], comparators=[right])}
                    )
                ),
            )
        if isinstance(stmt, ast.If):
            for test in actions._ordering(item):
                yield 6, "boundary", ast.unparse(deepcopy(root, {id(item): test}))
    if isinstance(stmt, ast.If) and isinstance(root, ast.BoolOp) and len(root.values) == 2:
        # Never introduce or replay side effects when reducing a Boolean expression.
        if any(
            isinstance(node, (ast.Call, ast.NamedExpr, ast.Await, ast.Yield, ast.YieldFrom))
            for node in ast.walk(root)
        ):
            return
        for part in root.values:
            if isinstance(part, (ast.Attribute, ast.Name, ast.Compare)):
                yield 3, "restrict_branch", ast.unparse(part)


def _snapshots(repo, sites, sources, profile, issue):
    """Reused iterator in a repeated inner loop. Do not cache a changing expression."""
    if not re.search(r"\b(generator|iterator|single.pass|one.shot|exhaust\w*)\b", issue, re.I):
        return
    if re.search(r"\b(infinite|unbounded|streaming|lazy)\b", issue, re.I):
        return
    for at in profile.ranked:
        outer = profile.flow.nodes[at]
        fn = profile.flow.functions[at[0]]
        if not isinstance(outer, ast.For) or outer not in fn.body or at not in profile.repeated:
            continue
        params = {a.arg for a in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs)}
        for inner in outer.body:
            if not isinstance(inner, ast.For) or not isinstance(inner.iter, ast.Name):
                continue
            name = inner.iter.id
            target = f"{at[0]}:{inner.lineno}"
            if name not in params or target not in profile.repeated or target not in profile.ranked:
                continue
            # No use in an unrelated expression, mutation or inner binding.
            reads = [n for n in ast.walk(outer) if isinstance(n, ast.Name) and n.id == name]
            if reads != [inner.iter]:
                continue
            line = f"{name} = tuple({name})"
            change = dict(at=at, op="before", new=line)
            try:
                proposal = causal_edit.build(
                    repo, sites, sources, dict(at=at, python=line), prepared=(change, [])
                )
                yield actions.Action(
                    at,
                    "snapshot",
                    line,
                    identity(proposal),
                    reliable_agent._hypothesis(change),
                    proposal,
                )
            except INVALID:
                continue


def _postconditions(repo, sites, sources, profile, observations):
    """Restore a skipped guard at the first statement after the suppression scope."""
    if not observations:
        return
    for tag, fn in profile.flow.functions.items():
        for block, following in zip(fn.body, fn.body[1:]):
            if not isinstance(block, ast.With) or len(block.items) != 1:
                continue
            call = block.items[0].context_expr
            at = f"{tag}:{following.lineno}"
            if (
                at not in profile.ranked
                or not isinstance(call, ast.Call)
                or getattr(call.func, "id", None) != "suppress"
                or len(call.args) != 1
                or not isinstance(call.args[0], ast.Name)
            ):
                continue
            for guard in block.body:
                if not (
                    isinstance(guard, ast.If)
                    and not guard.orelse
                    and len(guard.body) == 1
                    and isinstance(guard.body[0], ast.Raise)
                ):
                    continue
                visited = profile.visits[f"{tag}:{guard.lineno}"]
                if not visited.intersection(profile.stable) or visited.intersection(profile.failed):
                    continue

                def interrupted(i):
                    for line, event, kind in observations[i]["events"]:
                        if event != "exception" or kind != call.args[0].id:
                            continue
                        source = profile.flow.site(line)
                        if source and source.startswith(tag + ":"):
                            n = profile.flow.nodes[source].lineno
                            if block.lineno < n < guard.lineno:
                                return True
                    return False

                if not any(interrupted(i) for i in profile.failed if i in profile.visits[at]):
                    continue
                text = "if " + ast.unparse(guard.test) + ": " + ast.unparse(guard.body[0])
                if len(text.encode()) > 290:
                    continue
                try:
                    proposal = bounds.build(
                        repo, sites, sources, dict(at=at, python=text, op="before")
                    )
                    if "postcondition" not in proposal["repairs"]:
                        continue
                    yield actions.Action(
                        at,
                        "postcondition",
                        text,
                        identity(proposal),
                        reliable_agent._hypothesis(proposal["edits"][0]),
                        proposal,
                    )
                except INVALID:
                    continue


def catalog(repo, sites, sources, profile, *, issue="", observations=None):
    """Merge candidates by executable syntax, preserving the first attribution."""
    regular = []
    for item in actions.catalog(repo, sites, sources, profile):
        try:
            preserve_callbacks(profile, item.proposal)
        except EditError:
            continue
        regular.append(item)
    ranked = [(4 + i, item) for i, item in enumerate(regular)]
    seen = {x.syntax for x in regular}
    for item in (
        *_snapshots(repo, sites, sources, profile, issue),
        *_postconditions(repo, sites, sources, profile, observations),
    ):
        if item.syntax not in seen:
            ranked.append((0, item))
            seen.add(item.syntax)
    checks = 0
    for index, at in enumerate(profile.ranked):
        for cost, kind, value in _extra(profile, at):
            checks += 1
            if checks > 24:
                break
            try:
                proposal = compile_change(repo, sites, sources, profile, at, value)
                key = identity(proposal)
                if key in seen:
                    continue
                hyp = reliable_agent._hypothesis(proposal["edits"][0])
                payload = _line(
                    sources[at[0]],
                    profile.flow.nodes[at],
                    operand(profile.flow.nodes[at]),
                    ast.parse(value, mode="eval").body,
                )
                ranked.append((cost + index, actions.Action(at, kind, payload, key, hyp, proposal)))
                seen.add(key)
            except INVALID:
                continue
    return [item for _, item in sorted(ranked, key=lambda p: p[0])][:LIMIT]
