"""Offer unique variable reads in simple one-line statements, without offering answers."""

import ast
from collections import Counter
from . import atomic_edit as editor
from .edit_policy import check


def _parse(text, header):
    return ast.parse(text + "\n    pass" if header else text)


def _reads(source, tag, selected):
    fn = editor.function(source)
    allowed = {n.arg for n in ast.walk(fn.args) if isinstance(n, ast.arg)}
    allowed.update(
        n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
    )
    allowed.difference_update(("self", "cls"))
    spans = editor.anchors(source)
    for i, line in enumerate(source.split("\n"), 1):
        at = f"{tag}:{i}"
        if at not in selected or str(i) not in spans:
            continue
        text = line.strip()
        header = text.endswith(":") and text.startswith(("if ", "for "))
        if not header and spans[str(i)][1] != i:
            continue
        try:
            tree = _parse(text, header)
        except SyntaxError:
            continue
        if (
            len(tree.body) != 1
            or not isinstance(
                tree.body[0], (ast.Assign, ast.Return, ast.If, ast.For, ast.AugAssign)
            )
            or any(
                isinstance(n, (ast.Lambda, ast.NamedExpr, ast.comprehension, ast.JoinedStr))
                for n in ast.walk(tree)
            )
        ):
            continue
        nodes = [
            n for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
        ]
        counts = Counter(n.id for n in nodes)
        callee = {n.func for n in ast.walk(tree) if isinstance(n, ast.Call)}
        for node in nodes:
            if counts[node.id] == 1 and node.id in allowed and node not in callee:
                yield at + "|" + node.id, (tree, node, text, header)


def operands(sources, choices):
    selected = set(choices)
    return dict(
        item for tag, source in sorted(sources.items()) for item in _reads(source, tag, selected)
    )


def replace(sources, reply):
    key = reply["at"]
    at = key.split("|", 1)[0]
    table = operands(sources, [at])
    check(key in table, "scope", "invalid_anchor")
    tree, node, text, header = table[key]
    raw = reply["instead"].strip()
    check(
        raw and len(raw.encode()) <= 512 and not any(ord(c) < 32 for c in raw),
        "syntax",
        "invalid_text",
    )
    expr = ast.parse(raw, mode="eval").body
    check(
        any(isinstance(n, ast.Name) for n in ast.walk(expr))
        and not any(
            isinstance(n, (ast.Lambda, ast.NamedExpr, ast.Yield, ast.YieldFrom, ast.Await))
            for n in ast.walk(expr)
        ),
        "policy",
        "invalid_expression",
    )
    src = text.encode()
    # CPython columns count UTF-8 bytes. Parentheses keep the surrounding operators intact.
    new = (
        src[: node.col_offset] + b"(" + raw.encode() + b")" + src[node.end_col_offset :]
    ).decode()

    class Substitute(ast.NodeTransformer):
        def visit_Name(self, current):
            return expr if current is node else current

    expected = Substitute().visit(tree)
    check(ast.dump(expected) == ast.dump(_parse(new, header)), "scope", "expression_drift")
    return dict(at=at, op="header" if header else "replace", new=new), []
