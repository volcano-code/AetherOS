"""Source-only rewrite families. No model, test labels, task identity or historical fixes."""

import ast
import json
from math import sqrt
import re

from aetheros.history import fourteen_search as previous
from aetheros.history.snapshot import digest
from .guided import tokens


def lexical(payload):
    """Binary term-vector cosine in the same rank-fusion interface as the dense encoder."""
    query, *docs = map(tokens, json.loads(payload))
    scores = [round(10**9 * len(query & d) / sqrt(max(1, len(query) * len(d)))) for d in docs]
    return dict(method="term_cosine", input_sha256=digest(payload), cosines=scores)


def generate(text, issue, rank):
    tree = ast.parse(text)
    fn = tree.body[0]
    lines = text.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line.encode()))
    hot = {s["at"]: s["score"] for s in rank}
    words = tokens(issue)
    numbers = sorted(set(re.findall(r"(?<![\w.])\d{1,6}(?![\w.])", issue)))
    args = [a.arg for a in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs]
    options = {}
    original = ast.unparse(tree)
    raw = text.encode()

    def offer(node, replacement, family, weight):
        if len(options) >= 120 or node.lineno == 1:
            return
        start = offsets[node.lineno - 1] + node.col_offset
        stop = offsets[node.end_lineno - 1] + node.end_col_offset
        code = (raw[:start] + replacement.encode() + raw[stop:]).decode()
        try:
            normalized = ast.unparse(ast.parse(code))
        except (SyntaxError, ValueError, RecursionError):
            return
        if normalized == original:
            return
        score = (
            weight + 2 * hot.get(node.lineno, 0) + min(2, len(words & tokens(replacement)) * 0.3)
        )
        options.setdefault(normalized, (score, previous.Option(node.lineno, family, code)))

    for node in ast.walk(fn):
        fmt = ast.unparse
        if isinstance(node, ast.If):
            test = fmt(node.test)
            offer(node.test, f"not ({test})", "invert_guard", 1)
            if isinstance(node.test, ast.Name):
                offer(node.test, f"{test} is not None", "presence", 4)
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            a, b = fmt(node.left), fmt(node.comparators[0])
            opposites = {
                ast.In: "not in",
                ast.NotIn: "in",
                ast.Is: "is not",
                ast.IsNot: "is",
                ast.Eq: "!=",
                ast.NotEq: "==",
                ast.Lt: "<=",
                ast.Gt: ">=",
                ast.LtE: "<",
                ast.GtE: ">",
            }
            op = opposites.get(type(node.ops[0]))
            if op:
                offer(node, f"({a} {op} {b})", "boundary", 3)
            if isinstance(node.ops[0], ast.In) and b in args:
                offer(node, f"({a} in {b} or not {b})", "empty_filter", 6)
        if isinstance(node, ast.BinOp):
            left, right = fmt(node.left), fmt(node.right)
            alt = {ast.Add: "-", ast.Sub: "+", ast.Mult: "/", ast.Div: "*", ast.FloorDiv: "/"}.get(
                type(node.op)
            )
            if alt:
                offer(node, f"({left} {alt} {right})", "arithmetic", 2)
            if isinstance(node.op, (ast.Sub, ast.Div, ast.FloorDiv)):
                offer(
                    node,
                    f"({right} { {ast.Sub: '-', ast.Div: '/', ast.FloorDiv: '//'}[type(node.op)] } {left})",
                    "reverse",
                    1,
                )
        if isinstance(node, ast.BoolOp):
            glue = " or " if isinstance(node.op, ast.And) else " and "
            offer(node, "(" + glue.join(f"({fmt(v)})" for v in node.values) + ")", "boolean", 3)
        if isinstance(node, ast.Constant):
            v = node.value
            if type(v) is bool:
                offer(node, str(not v), "flag", 3)
            if type(v) is int:
                for n in numbers:
                    offer(node, n, "reported_limit", 5)
                for n in [v + 1, v - 1, 0, 1]:
                    offer(node, str(n), "offset", 1)
        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.ctx, ast.Load)
            and not isinstance(node.slice, (ast.Slice, ast.Tuple))
        ):
            value, key = fmt(node.value), fmt(node.slice)
            offer(node, f"{value}.get({key})", "optional_key", 4)
            if isinstance(node.slice, ast.Constant) and type(node.slice.value) is int:
                for n in ("-1", "0", "1"):
                    offer(node, f"{value}[{n}]", "index", 2)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            attr = node.func.attr
            for old, new in (
                ("lower", "upper"),
                ("upper", "lower"),
                ("split", "rsplit"),
                ("lstrip", "strip"),
                ("rstrip", "strip"),
            ):
                if attr == old:
                    offer(node.func, fmt(node.func.value) + "." + new, "string_op", 2)
            if attr == "get" and len(node.args) == 1:
                for v in ("False", "0", "''", "[]"):
                    offer(
                        node,
                        fmt(node.func) + "(" + fmt(node.args[0]) + ", " + v + ")",
                        "fallback",
                        1,
                    )
        if isinstance(node, ast.Return) and node.value:
            v = fmt(node.value)
            if isinstance(node.value, (ast.Name, ast.Attribute, ast.Subscript)):
                for op in ("list", "dict", "sorted", "str", "int", "bool"):
                    score = 5 if words & {"copy", "mutable", "cache", "sorted", op} else 0.5
                    offer(node.value, f"{op}({v})", "convert_" + op, score)
                for mode in ("strip", "lower", "upper"):
                    offer(node.value, f"{v}.{mode}()", "normalize", 4 if mode in words else 0.5)
                for arg in args:
                    if arg not in ("self", "cls"):
                        offer(node.value, arg, "argument", 1)
            if isinstance(node.value, ast.Call) and "dict" in words | tokens(
                fn.returns and fmt(fn.returns) or ""
            ):
                offer(node.value, f"{v} if isinstance({v}, dict) else None", "type_guard", 3)
    for option in previous.generate(text, issue, rank, []):
        options.setdefault(ast.unparse(ast.parse(option.code)), (2 + hot.get(option.at, 0), option))
    return [
        opt
        for _, opt in sorted(
            options.values(), key=lambda pair: (-pair[0], pair[1].at, pair[1].family, pair[1].code)
        )
    ][:48]
