"""Small, source-derived alternatives for a failed first attempt.

No task identifiers, repository names, expected values, reference versions or test
inputs are used as replacement code. The first-stage validator must accept each
proposal before it can be offered. Only the chosen proposal may be executed.
"""

import ast
from copy import deepcopy
from dataclasses import dataclass

from . import causal_edit, causal_flow, reliable_agent
from .edit_policy import EditError, PURE

LIMIT = 12
MAX_CHECKS = 40


@dataclass(frozen=True)
class Action:
    at: str
    kind: str
    python: str
    syntax: str
    hypothesis: str
    proposal: dict

    def public(self):
        return dict(
            at=self.at, kind=self.kind, op=self.proposal["edits"][0]["op"], python=self.python
        )


@dataclass(frozen=True)
class Suggestion:
    priority: int
    kind: str
    python: str
    op: str = "replace"


def _value(text):
    return ast.parse(text, mode="eval").body


def _replace(root, source, replacement):
    return deepcopy(root, {id(source): replacement})


def _simple(node):
    return isinstance(node, (ast.Name, ast.Constant)) or (
        isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
    )


def _ordering(node):
    """Use the equivalent strict direction for a negated weak boundary."""
    negative = isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not)
    test = node.operand if negative else node
    if not isinstance(test, ast.Compare) or len(test.ops) != 1:
        return
    opposite = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt}
    if negative:
        opposite = {ast.Gt: ast.Lt, ast.Lt: ast.Gt, ast.LtE: ast.GtE, ast.GtE: ast.LtE}
    op = opposite.get(type(test.ops[0]))
    if op:
        yield ast.Compare(left=test.left, ops=[op()], comparators=test.comparators)


def _forwardable(fn, call, site):
    name = ast.unparse(call.func)
    if name in PURE or any(k.arg is None for k in call.keywords):
        return []
    parameters = {p.arg for p in fn.args.args + fn.args.kwonlyargs}
    existing = {k.arg for k in call.keywords}
    kwargs = {
        kw.arg
        for other in ast.walk(fn)
        if isinstance(other, ast.Call) and other is not call
        for kw in other.keywords
        if isinstance(kw.value, ast.Name) and kw.arg == kw.value.id
    }
    if name == fn.name:
        kwargs.update(site)
    sent = {arg.id for arg in call.args if isinstance(arg, ast.Name)}
    return sorted((kwargs & parameters) - existing - sent)[:3]


def _zero_guard(node, fn):
    """Reuse a local classification branch when a zero denominator has no result."""
    if (
        not isinstance(node, ast.Assign)
        or len(node.targets) != 1
        or not isinstance(node.targets[0], ast.Name)
    ):
        return
    for part in ast.walk(node.value):
        if not isinstance(part, ast.BinOp) or not isinstance(
            part.op, (ast.Div, ast.Mod, ast.FloorDiv)
        ):
            continue
        if not all(
            isinstance(n, (ast.Name, ast.Load, ast.Constant, ast.BinOp, ast.Mult, ast.Sub, ast.Add))
            for n in ast.walk(part.right)
        ) or not any(isinstance(x, ast.Name) for x in ast.walk(part.right)):
            continue
        for stmt in ast.walk(fn):
            if not isinstance(stmt, ast.If) or stmt.lineno <= node.lineno or len(stmt.body) != 1:
                continue
            test = stmt.test
            result = stmt.body[0]
            if (
                isinstance(test, ast.Compare)
                and isinstance(test.left, ast.Name)
                and test.left.id == node.targets[0].id
                and isinstance(result, ast.Return)
                and all(
                    isinstance(n, (ast.Return, ast.Constant, ast.UnaryOp, ast.USub, ast.UAdd))
                    for n in ast.walk(result)
                )
            ):
                code = f"if {ast.unparse(part.right)} == 0: {ast.unparse(result)}"
                yield Suggestion(0, "zero", code, "before")


def _count_guard(node):
    """A negative target is impossible for a cardinality and invalid as a slice limit."""
    if not isinstance(node, ast.Return):
        return
    test = node.value
    if not (
        isinstance(test, ast.Compare)
        and len(test.ops) == 1
        and isinstance(test.ops[0], ast.Eq)
        and isinstance(test.left, ast.Call)
        and isinstance(test.comparators[0], ast.Name)
    ):
        return
    target = test.comparators[0].id
    for call in ast.walk(test.left):
        if (
            isinstance(call, ast.Call)
            and getattr(call.func, "id", None) == "islice"
            and len(call.args) in (2, 3)
            and any(isinstance(x, ast.Name) and x.id == target for x in ast.walk(call.args[-1]))
        ):
            yield Suggestion(1, "count", f"return {target} >= 0 and ({ast.unparse(test)})")
            return


def _failure_actions(profile, at, node, fn):
    if at not in profile.origins:
        return
    exceptions = profile.exceptions[at]
    if "ValueError" in exceptions:
        yield from _count_guard(node)
    if "ZeroDivisionError" in exceptions:
        yield from _zero_guard(node, fn)
    if isinstance(node, ast.Assert) and "AssertionError" in exceptions:
        if not any(
            isinstance(n, ast.Call) and getattr(n.func, "id", None) not in PURE
            for n in ast.walk(node.test)
        ):
            errors = set()
            for other in ast.walk(fn):
                if isinstance(other, ast.Raise):
                    kind = other.exc.func if isinstance(other.exc, ast.Call) else other.exc
                    if isinstance(kind, ast.Name) and kind.id in PURE and kind.id.endswith("Error"):
                        errors.add(kind.id)
            for error in sorted(errors):
                yield Suggestion(
                    1, "validation", f"if not ({ast.unparse(node.test)}): raise {error}", "before"
                )
    if (
        isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and at in profile.repeated
        and "TimeoutError" in exceptions
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Attribute)
        and node.value.func.attr in ("read", "readline")
        and any(
            isinstance(profile.flow.nodes[k], ast.While)
            for k, _ in profile.flow.points[at].controls
        )
    ):
        yield Suggestion(1, "eof", f"if not {node.targets[0].id}: return", "after")


def _full_prefix(test):
    if not (
        isinstance(test, ast.Compare)
        and len(test.ops) == 1
        and isinstance(test.ops[0], ast.In)
        and isinstance(test.left, ast.Subscript)
        and isinstance(test.left.value, ast.Name)
    ):
        return
    part = test.left.slice
    if (
        isinstance(part, ast.Slice)
        and part.step is None
        and (part.lower is None or isinstance(part.lower, ast.Constant) and part.lower.value == 0)
        and isinstance(part.upper, ast.Constant)
        and type(part.upper.value) is int
        and part.upper.value > 0
    ):
        enough = _value(f"len({test.left.value.id}) >= {part.upper.value}")
        yield ast.BoolOp(op=ast.And(), values=[enough, test])


def _loop_values(profile, point):
    for key, kind in reversed(point.controls):
        loop = profile.flow.nodes[key]
        if kind == "body" and isinstance(loop, ast.For) and isinstance(loop.target, ast.Name):
            source = loop.iter
            if (
                isinstance(source, ast.Call)
                and getattr(source.func, "id", None) == "map"
                and len(source.args) == 2
            ):
                source = source.args[1]
            if isinstance(source, ast.Name) and source.id != loop.target.id:
                yield source.id, loop.target.id


def _alternatives(profile, at):
    node = profile.flow.nodes[at]
    fn = profile.flow.functions[at[0]]
    point = profile.flow.points[at]
    branch = isinstance(node, (ast.If, ast.While))
    if not (
        branch
        or isinstance(
            node,
            (ast.Return, ast.Assign, ast.AnnAssign, ast.Raise, ast.Expr, ast.AugAssign, ast.Assert),
        )
    ):
        return
    root = node.test if branch else node

    def change(loc, value, kind, priority):
        text = ast.unparse(_replace(root, loc, value))
        if branch:
            text = ("if " if isinstance(node, ast.If) else "while ") + text + ":"
        return Suggestion(priority, kind, text)

    yield from _failure_actions(profile, at, node, fn)
    if isinstance(node, ast.If):
        for condition in _full_prefix(node.test):
            yield change(node.test, condition, "prefix", 1)
    if isinstance(node, ast.Raise):
        for outer, inner in _loop_values(profile, point):
            for arg in ast.walk(node):
                if isinstance(arg, ast.FormattedValue) and getattr(arg.value, "id", None) == outer:
                    yield change(arg.value, _value(inner), "item", 1)
    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
        blocks = [k for k, side in point.controls if side == "handler"]
        if (
            any(isinstance(profile.flow.nodes[k], causal_flow.LOOPS) for k, _ in point.controls)
            and any(isinstance(n, ast.Yield) for n in ast.walk(fn))
            and any(
                handler.body[-1] is node and getattr(handler.type, "id", None) == "StopIteration"
                for k in blocks
                for handler in getattr(profile.flow.nodes[k], "handlers", [])
            )
        ):
            yield Suggestion(0, "terminate", "return", "after")
    if at in profile.surplus and fn.args.vararg:
        name = fn.args.vararg.arg
        if name in point.reads:
            yield Suggestion(0, "empty", f"if not {name}: return", "before")
    if (
        branch
        and isinstance(root, ast.Subscript)
        and not isinstance(root.slice, ast.Slice)
        and _simple(root.value)
    ):
        yield change(
            root, _value(f"{ast.unparse(root.value)}.get({ast.unparse(root.slice)})"), "lookup", 2
        )
    if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Name) and node.exc.id in PURE:
        # Distinguish invalid dimensions from an out-of-range lookup. A
        # compound decision can have two causes with different sibling errors.
        parent = profile.flow.nodes[point.controls[-1][0]] if point.controls else None
        test = getattr(parent, "test", None)
        if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or) and len(test.values) == 2:
            for alt in ast.walk(fn):
                if (
                    isinstance(alt, ast.Raise)
                    and isinstance(alt.exc, ast.Name)
                    and alt.exc.id in PURE
                    and alt.exc.id != node.exc.id
                ):
                    for term in test.values:
                        if all(
                            isinstance(
                                n, (ast.Name, ast.Load, ast.Constant, ast.Compare, ast.cmpop)
                            )
                            for n in ast.walk(term)
                        ):
                            yield change(
                                node.exc,
                                ast.IfExp(test=term, body=node.exc, orelse=alt.exc),
                                "exception",
                                1,
                            )

    inverted = {
        n.operand
        for n in ast.walk(root)
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not)
    }
    for expr in ast.walk(root):
        if (
            at in profile.literals
            and isinstance(expr, ast.Constant)
            and type(expr.value) is str
            and len(expr.value) == 2
            and not expr.value[0].isalnum()
            and not expr.value[0].isspace()
            and expr.value.endswith(" ")
            and isinstance(node, (ast.Expr, ast.Return))
        ):
            yield change(expr, ast.Constant(value=" " + expr.value), "spacing", 1)
        if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.Or) and len(expr.values) == 2:
            value, default = expr.values
            if isinstance(value, ast.Name) and not branch:
                name = value.id
                yield change(
                    expr,
                    ast.IfExp(test=_value(f"{name} is not None"), body=value, orelse=default),
                    "default",
                    1,
                )
                if isinstance(node, ast.Return) and isinstance(
                    default, (ast.Tuple, ast.List, ast.Dict)
                ):
                    yield Suggestion(2, "missing", f"if {name} is None: return None", "before")
        if isinstance(expr, ast.Call):
            for key in _forwardable(fn, expr, profile.omitted[at]):
                new = deepcopy(expr)
                new.keywords.append(ast.keyword(arg=key, value=_value(key)))
                yield change(expr, new, "forward", 1)
            if (
                isinstance(expr.func, ast.Attribute)
                and expr.func.attr in ("format", "format_map")
                and isinstance(expr.func.value, ast.Name)
            ):
                yield change(expr, expr.func.value, "unformatted", 3)
        if (
            isinstance(expr, ast.GeneratorExp)
            and isinstance(expr.elt, ast.Subscript)
            and isinstance(expr.elt.slice, ast.Slice)
        ):
            for ctor in ("tuple", "list"):
                yield change(
                    expr.elt, ast.Call(func=_value(ctor), args=[expr.elt], keywords=[]), "shape", 4
                )
        if isinstance(expr, ast.BinOp) and isinstance(expr.op, (ast.Add, ast.Sub)):
            op = ast.Add() if isinstance(expr.op, ast.Sub) else ast.Sub()
            yield change(expr, ast.BinOp(left=expr.left, op=op, right=expr.right), "arithmetic", 11)
        if branch and expr not in inverted:
            # Offer one direction per negated ordering, not both forms.
            for updated in _ordering(expr):
                yield change(expr, updated, "boundary", 2 if isinstance(expr, ast.UnaryOp) else 5)


def catalog(repo, sites, sources, profile):
    """Return independently validated, single-location alternatives, without executing any."""
    pool = []
    for index, at in enumerate(profile.ranked):
        for idea in _alternatives(profile, at):
            if len(idea.python.encode()) <= 290:
                pool.append((idea.priority * 3 + index, at, idea))
    seen = set()
    output = []
    for _, at, idea in sorted(pool, key=lambda v: v[0])[:MAX_CHECKS]:
        try:
            reply = dict(at=at, python=idea.python)
            prepared = None
            if idea.op == "before":
                reply["op"] = "before"
            elif idea.op == "after":
                prepared = (dict(at=at, op="after", new=idea.python), [])
            proposal = causal_edit.build(repo, sites, sources, reply, prepared=prepared)
            syntax = reliable_agent._syntax(proposal["code"])
            if syntax in seen:
                continue
            hypothesis = reliable_agent._hypothesis(proposal["edits"][0])
        except (
            EditError,
            SyntaxError,
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            RecursionError,
            OverflowError,
            StopIteration,
        ):
            continue
        seen.add(syntax)
        output.append(Action(at, idea.kind, idea.python, syntax, hypothesis, proposal))
        if len(output) == LIMIT:
            break
    return output
