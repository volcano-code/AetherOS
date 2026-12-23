"""Small repair operators over parent syntax, proposed only after a failed edit.

The enumerator receives no test outputs, fixed revisions or reference diffs.
It proposes hypotheses, not accepted edits. The same public approval gate
and isolated execution apply to every alternative.
"""
import ast
from collections import defaultdict
from copy import deepcopy
import re

from . import contract_edit, ten_patch as patch

BUDGET = 8
OPPOSITE = {ast.Gt: ast.Lt, ast.Lt: ast.Gt, ast.GtE: ast.LtE, ast.LtE: ast.GtE,
            ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.Is: ast.IsNot, ast.IsNot: ast.Is,
            ast.In: ast.NotIn, ast.NotIn: ast.In}
BOUNDARY = {ast.Gt: ast.GtE, ast.Lt: ast.LtE, ast.GtE: ast.Gt, ast.LtE: ast.Lt}


def _contract(source, cite, fn):
    """Detect unreachable ordered branches and return paths bypassing a container contract."""
    for n in ast.walk(fn):
        choices = []
        if isinstance(n, ast.If) and isinstance(n.test, ast.Compare):
            choices = [("compare", op) for op in ("<", ">")]
        if isinstance(n, ast.Return) and contract_edit._loads(n.value):
            choices = [("guard", kind) for kind in ("list", "dict")]
        for action, value in choices:
            correction = dict(action=action, line=str(n.lineno), value=value,
                              failed_assumption="The annotated or complementary case was not covered.")
            try:
                module, diff = contract_edit.render(source, cite, correction)
            except ValueError:
                continue
            yield dict(rule=action, line=n.lineno, value=value), module, diff


def _variants(n, words):
    """Smaller score first. Derive constants only from syntax and generic boundaries."""
    if isinstance(n, ast.Compare) and len(n.ops) == 1:
        op = type(n.ops[0])
        for group, weight in ((BOUNDARY, 2), (OPPOSITE, 3)):
            if op in group:
                value = deepcopy(n)
                value.ops[0] = group[op]()
                yield weight, "comparison", value
    if isinstance(n, ast.BoolOp):
        changed = deepcopy(n)
        changed.op = ast.And() if isinstance(n.op, ast.Or) else ast.Or()
        yield 3, "boolean", changed
        if len(n.values) == 2 and isinstance(n.op, ast.Or) and isinstance(n.values[0], ast.Name):
            a, b = n.values
            yield 1, "absence", ast.IfExp(test=ast.Compare(left=a, ops=[ast.IsNot()],
                                          comparators=[ast.Constant(value=None)]), body=a, orelse=b)
    if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
        yield 2, "negation", n.operand
    if isinstance(n, ast.BinOp):
        pairs = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Div: ast.FloorDiv, ast.FloorDiv: ast.Div,
                 ast.Mult: ast.Div, ast.BitAnd: ast.BitOr, ast.BitOr: ast.BitAnd}
        if type(n.op) in pairs:
            yield 5, "arithmetic", ast.BinOp(left=n.left, op=pairs[type(n.op)](), right=n.right)
    if isinstance(n, ast.Constant) and type(n.value) is bool:
        yield 3, "flag", ast.Constant(value=not n.value)
    if isinstance(n, ast.Constant) and type(n.value) is int and 0 <= n.value <= 2**31:
        for delta in (1, -1):
            yield 7, "boundary", ast.Constant(value=n.value+delta)
    if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
        swap = {"min": "max", "max": "min", "int": "round", "round": "int"}
        if n.func.id in swap:
            changed = deepcopy(n)
            changed.func.id = swap[n.func.id]
            yield 1 if changed.func.id in words else 4, "builtin", changed
    if isinstance(n, ast.IfExp):
        yield 3, "branch", ast.IfExp(test=n.test, body=n.orelse, orelse=n.body)


def enumerate_fixes(source, cite, issue, focus):
    text, _, _ = patch.pair_edit._validate(source, cite)
    fn = patch._function(text, cite)
    found = set()
    for info, module, diff in _contract(source, cite, fn):
        if module not in found:
            found.add(module)
            yield info, module, diff
    words = set(re.findall("[a-z]+", issue.lower()))
    lines = text.split("\n")
    proposals = []
    groups = defaultdict(list)
    nodes = [n for stmt in fn.body for n in ast.walk(stmt)]
    for n in nodes:
        if not isinstance(n, ast.expr) or n.lineno != n.end_lineno:
            continue
        original = lines[n.lineno-1].encode()
        for weight, rule, variant in _variants(n, words):
            new = ast.unparse(variant)
            replacement = new if isinstance(variant, ast.Constant) else "("+new+")"
            line = (original[:n.col_offset] + replacement.encode() + original[n.end_col_offset:]).decode()
            change = dict(at=str(n.lineno), end=str(n.lineno), new=line.strip())
            priority = weight - 3 * (n.lineno in focus)
            proposals.append((priority, rule, [change]))
            groups[(rule, patch._id(n), new)].append(change)
    for (rule, _, _), changes in groups.items():
        if 2 <= len(changes) <= patch.MAX_CHANGES and len({c["at"] for c in changes}) == len(changes):
            proposals.append((1, "coordinated_"+rule, changes))
    for _, rule, changes in sorted(proposals, key=lambda x: x[0])[:40]:
        try:
            module, diff = patch.render(source, cite, changes)
        except ValueError:
            continue
        if module not in found:
            found.add(module)
            yield dict(rule=rule, changes=changes), module, diff
