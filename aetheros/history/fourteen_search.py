"""Bounded mutation grammar over executed Python statements. No task IDs, fixed blobs or test oracles."""

import ast
from dataclasses import dataclass
import re

from .snapshot import digest


@dataclass(frozen=True)
class Option:
    at: int
    family: str
    code: str

    @property
    def key(self):
        return digest(ast.dump(ast.parse(self.code)).encode())

    @property
    def hypothesis(self):
        return (self.at, self.family)


def tokens(s):
    return set(re.findall(r"[a-z0-9]+", s.lower()))


def helpers(module, issue):
    """Only source-declared simple predicates whose names match the report."""
    result = []
    for node in ast.parse(module).body:
        if not isinstance(node, ast.FunctionDef):
            continue
        name = node.name
        args = node.args
        if (
            not node.decorator_list
            and not args.vararg
            and not args.kwarg
            and not args.kwonlyargs
            and (name.startswith(("is_", "has_", "can_")) or name.endswith("_mode"))
        ):
            count = len(args.args) + len(args.posonlyargs)
            if count <= 1 and (tokens(name) - {"is", "has", "can", "mode", "device"}) & tokens(
                issue
            ):
                result.append([name, count])
    return sorted(result)[:6]


def generate(text, issue, rank, available):
    (fn,) = ast.parse(text).body
    raw = text.split("\n")
    sites = {row["at"]: row["score"] for row in rank}
    options = {}
    args = [a.arg for a in fn.args.posonlyargs + fn.args.args]
    nodes = list(ast.walk(fn))
    parents = {child: node for node in nodes for child in ast.iter_child_nodes(node)}
    original = digest(ast.dump(ast.parse(text)).encode())

    def offer(at, family, replacement, priority, *, before=False):
        if at not in sites:
            return
        line = raw[at - 1]
        pad = line[: len(line) - len(line.lstrip())]
        change = "\n".join(pad + s for s in replacement.splitlines())
        lines = raw.copy()
        lines[at - 1] = change + ("\n" + line if before else "")
        code = "\n".join(lines)
        try:
            compile(code, "<structural>", "exec", dont_inherit=True)
        except (SyntaxError, ValueError, RecursionError, OverflowError):
            return
        option = Option(at, family, code)
        key = option.key
        if key != original:
            score = priority + sites[at] + 0.05 * len(tokens(line) & tokens(issue))
            if key not in options or score > options[key][0]:
                options[key] = (score, option)

    def expression(n, family, new, priority):
        if n.lineno == n.end_lineno:
            # AST offsets are UTF-8 byte offsets.
            line = raw[n.lineno - 1].encode()
            out = line[: n.col_offset] + new.encode() + line[n.end_col_offset :]
            offer(n.lineno, family, out.decode().lstrip(), priority)

    returns = [n.value for n in nodes if isinstance(n, ast.Return)]
    exits = sorted(
        {
            ast.unparse(x) if x is not None else "None"
            for x in returns
            if x is None
            or isinstance(x, ast.Constant)
            or (isinstance(x, ast.Name) and x.id in args)
        }
    )
    # A missing device or capability can require a guard before any backend access.
    entry = fn.body[int(ast.get_docstring(fn) is not None)].lineno
    for name, arity in available:
        if name == fn.name:
            continue
        for arg in args if arity else [""]:
            for value in exits or ["None"]:
                if value in ("True", "False", "None") or value in args:
                    offer(
                        entry,
                        f"predicate:{name}:{arg}:{value}",
                        f"if {name}({arg}):\n    return {value}",
                        3 + 0.1 * len(tokens(value) & tokens(issue)),
                        before=True,
                    )

    if (
        returns
        and all(isinstance(v, ast.Constant) and type(v.value) is bool for v in returns)
        and not isinstance(fn.body[-1], ast.Return)
    ):
        for value in ("False", "True"):
            code = text + "\n    return " + value
            try:
                compile(code, "<structural>", "exec")
            except SyntaxError:
                continue
            option = Option(fn.end_lineno, "fallthrough:" + value, code)
            options[option.key] = (3, option)

    for node in nodes:
        if getattr(node, "lineno", None) not in sites and not isinstance(
            node, (ast.BoolOp, ast.Call)
        ):
            continue
        if isinstance(node, ast.Call):
            if (
                isinstance(node.func, ast.Attribute)
                and len(node.args) == 1
                and isinstance(node.args[0], ast.Name)
            ):
                arg = node.args[0].id
                if arg in args and tokens(arg) & tokens(issue):
                    for sign in ("+", "-"):
                        expression(node.args[0], "argument:" + sign, f"({arg} {sign} 1)", 1)
            if isinstance(node.func, ast.Name) and node.func.id in ("min", "max"):
                op = node.func.id
                flip = "min" if op == "max" else "max"
                params = [ast.unparse(a) for a in node.args]
                if (
                    len(params) == 1
                    and isinstance(node.args[0], ast.Name)
                    and not any(k.arg == "default" for k in node.keywords)
                ):
                    expression(node, "empty", ast.unparse(node)[:-1] + ", default=None)", 3)
                if len(params) >= 3 and not node.keywords:
                    for i, p in enumerate(params):
                        rest = ", ".join(params[:i] + params[i + 1 :])
                        expression(
                            node,
                            "bound:" + str(i),
                            f"{flip}({p}, {op}({rest}))",
                            3 if isinstance(node.args[i], ast.Constant) else 1,
                        )
                expression(node.func, "extreme", flip, 0.3)
            if (
                isinstance(node.func, ast.Attribute)
                and node.func.attr == "get"
                and node.args
                and isinstance(node.func.value, ast.Name)
            ):
                obj = node.func.value.id
                key = node.args[0]
                if (
                    isinstance(key, ast.Constant)
                    and isinstance(key.value, str)
                    and key.value.lower() in issue.lower()
                ):
                    if obj in args:
                        offer(
                            entry,
                            "required:" + key.value,
                            f"if not {obj}.get({key.value!r}):\n    return None",
                            3,
                            before=True,
                        )
                owner = node
                while owner in parents and not isinstance(owner, ast.stmt):
                    owner = parents[owner]
                if isinstance(parents.get(owner), ast.For):
                    offer(
                        owner.lineno,
                        "mapping:" + obj,
                        f"if not isinstance({obj}, dict):\n    continue",
                        2.5,
                        before=True,
                    )
                    expression(node.func.value, "fallback:" + obj, f"({obj} or {{}})", 0.5)
        elif isinstance(node, ast.BoolOp):
            for i, part in enumerate(node.values):
                # Multi-line return dictionaries belong to their enclosing return.
                owner = node
                while owner in parents and not isinstance(owner, ast.stmt):
                    owner = parents[owner]
                if owner.lineno in sites:
                    sites[node.lineno] = sites[owner.lineno]
                    expression(node, "short_circuit:" + str(i), ast.unparse(part), 2)
        elif (
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Name)
            and isinstance(node.slice, ast.Tuple)
        ):
            for axis, index in enumerate(node.slice.elts):
                if isinstance(index, ast.Slice) and (index.lower or index.upper):
                    name = node.value.id
                    expression(
                        node,
                        "broadcast:" + str(axis),
                        f"({name} if {name}.shape[{axis}] == 1 else {ast.unparse(node)})",
                        2,
                    )
        elif isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub)):
            if isinstance(node.right, ast.Constant) and type(node.right.value) is int:
                for step in (1, -1):
                    expression(node.right, "offset:" + str(step), str(node.right.value + step), 1.5)
        elif isinstance(node, ast.Compare) and len(node.ops) == 1:
            swap = {
                ast.Lt: "<=",
                ast.Gt: ">=",
                ast.LtE: "<",
                ast.GtE: ">",
                ast.Eq: "!=",
                ast.NotEq: "==",
            }
            if type(node.ops[0]) in swap:
                expression(
                    node,
                    "comparison",
                    f"{ast.unparse(node.left)} {swap[type(node.ops[0])]} "
                    f"{ast.unparse(node.comparators[0])}",
                    0.5,
                )
        elif isinstance(node, ast.Return) and isinstance(node.value, ast.Name):
            for arg in args:
                if arg != node.value.id and tokens(arg) & tokens(node.value.id):
                    expression(node.value, "return:" + arg, arg, 0.1)
    return [
        v
        for _, v in sorted(options.values(), key=lambda p: (-p[0], p[1].at, p[1].family, p[1].key))
    ][:24]


def next_option(pool, tried):
    """Ban exact AST repeats and previously disproved hypotheses, deprioritize stagnant sites."""
    keys = {a["ast"] for a in tried}
    hypotheses = {(a["at"], a["family"]) for a in tried}
    stagnant = {a["at"] for a in tried if a["regressed"] or (a["failed"] and not a["repaired"])}
    allowed = [c for c in pool if c.key not in keys and c.hypothesis not in hypotheses]
    return min(allowed, key=lambda c: c.at in stagnant, default=None)
