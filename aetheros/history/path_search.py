"""Alternative hypotheses on executed statements. Inputs and fixed commits are never mined for literals."""
import ast
import re

from . import path_patch, ten_patch, ten_alternatives as previous

LIMIT = 16


def _offer(node, issue, optional, params):
    """Offer syntax-preserving local transformations for common boundary problems."""
    segment = ast.unparse
    if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Slice):
        for edge in (node.slice.lower, node.slice.upper):
            if edge and isinstance(edge, (ast.Name, ast.BinOp)):
                for sign in ("+", "-"):
                    yield 2, edge, f"({segment(edge)} {sign} 1)", "inclusive_slice"
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        other = node.comparators[0]
        if isinstance(other, ast.Constant) and other.value is None:
            if isinstance(node.ops[0], (ast.Is, ast.Eq)):
                yield 1, node, f"not ({segment(node.left)})", "empty_or_missing"
            elif isinstance(node.ops[0], (ast.IsNot, ast.NotEq)):
                yield 1, node, f"bool({segment(node.left)})", "empty_or_missing"
    if isinstance(node, ast.If) and isinstance(node.test, ast.Name):
        for op in ("is not", "is"):
            yield 2, node.test, f"{node.test.id} {op} None", "distinguish_missing"
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in params:
        if optional:
            for default in ('""', "{}", "[]"):
                yield 1, node.value, f"({node.value.id} or {default})", "missing_receiver"
    if isinstance(node, ast.Call):
        name = getattr(node.func, "id", getattr(node.func, "attr", None))
        for value in node.keywords:
            if isinstance(value.value, ast.Constant) and type(value.value.value) is bool:
                yield 2, value.value, repr(not value.value.value), "boolean_keyword"
        if name in {"int", "str", "float", "list", "tuple", "bool"} and len(node.args) == 1:
            yield 5, node, segment(node.args[0]), "remove_conversion"
        if len(node.args) == 1 and not isinstance(node.args[0], ast.Starred):
            yield 3, node.args[0], "*"+segment(node.args[0]), "unpack"
        if len(node.args) == 2 and all(isinstance(a, ast.Name) for a in node.args):
            first, last = node.args
            if first.lineno == last.end_lineno:
                import copy
                flipped = copy.deepcopy(node)
                flipped.args.reverse()
                yield 5, node, segment(flipped), "reverse_arguments"
    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in params:
        if re.search("space|trim|blank|strip|leading|trailing", issue):
            yield 2, node, node.id+".strip()", "trim"
        if re.search("lower|case.insensitive|casing|uppercase", issue):
            yield 2, node, node.id+".lower()", "normalize_case"
        if re.search("order|reverse", issue):
            yield 5, node, node.id+"[::-1]", "reverse"
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        if node.value in {"/", "\\", " ", "-", "_", ".", ":", ",", ";", ""}:
            for other in ("", " ", "/", "_", "-"):
                if node.value != other:
                    yield 8, node, repr(other), "separator"
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Sub, ast.Div, ast.FloorDiv)):
        if isinstance(node.left, ast.Name) and isinstance(node.right, ast.Name):
            swapped = ast.BinOp(left=node.right, op=node.op, right=node.left)
            yield 4, node, "("+segment(swapped)+")", "reverse_operands"
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)):
        yield 3, node.right, f"({segment(node.right)} or 1)", "zero_divisor"


def alternatives(source, cite, issue, feedback, focus):
    text = source.decode()
    fn = ten_patch._function(text, cite)
    lines = text.splitlines()
    params = {n.arg for n in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs)} - {"self", "cls"}
    optional = bool(re.search(r"missing|null|none|optional|absent|empty|not set", issue, re.I))
    priority = []
    for stmt in fn.body:
        for expr in ast.walk(stmt):
            for cost, part, value, reason in _offer(expr, issue.lower(), optional, params):
                if part.lineno != part.end_lineno:
                    continue
                raw = lines[part.lineno-1].encode()
                replacement = (raw[:part.col_offset] + value.encode() + raw[part.end_col_offset:]).decode()
                points = cost - 2*(part.lineno in focus) - (part.lineno in feedback)
                priority.append((points, reason, part.lineno, replacement))
    base = list(previous.enumerate_fixes(source, cite, issue, focus))
    for info, module, diff in base[:5]:
        yield info, module, diff
    for _, reason, line, new in sorted(priority, key=lambda p: p[0])[:28]:
        spec = dict(find=lines[line-1].strip(), replace=new.strip())
        try:
            module, diff, changes = path_patch.render(source, cite, [spec])
        except ValueError:
            continue
        yield dict(rule=reason, changes=changes), module, diff
    yield from base[5:]
