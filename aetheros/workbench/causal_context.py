"""Optional module constants for isolated public execution.

Only copy a small, closed set of declarations from the exact parent. No imports
or evaluation of repository expressions take place in the workbench process.
The model, dashboard and approval queue receive no declaration values.
"""

import ast
from collections import Counter, defaultdict
from dataclasses import dataclass

from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint
from aetheros.history.snapshot import digest
from . import execution_context
from .causal_flow import MUTATORS, _root

VERSION = "R5-03.3"
MAX_BINDINGS = 12
MAX_BYTES = 8192
MAX_ITEMS = 256
BUILTINS = {"enumerate", "list", "tuple", "zip"}


@dataclass(frozen=True)
class Context:
    prefix: str = ""
    lines: tuple[int, ...] = ()

    def receipt(self):
        return dict(lines=list(self.lines), digest=fingerprint([VERSION, self.lines, self.prefix]))

    def trace(self, program, driver, rows, *, run=None):
        execute = run or execution_context.spectrum
        results = execute(self.prefix + program, driver, rows)
        if not self.prefix or not results:
            return results
        shift = self.prefix.count("\n")
        limit = program.count("\n") + 1

        def local(events):
            require(
                all(type(line) is int and 1 <= line - shift <= limit for line, *_ in events),
                "trace outside the function body",
            )
            return [[line - shift, *more] for line, *more in events]

        try:
            return [
                {
                    **row,
                    "events": local(row["events"]),
                    **({"frames": local(row["frames"])} if "frames" in row else {}),
                }
                for row in results
            ]
        except (ValueError, TypeError, KeyError):
            return None


def _declared(tree):
    """Count shadowing, competing writers and mutations conservatively."""
    writes = Counter()
    aliases = defaultdict(set)
    modified = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            source = _root(node.value)
            if source:
                for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    if isinstance(target, ast.Name):
                        aliases[target.id].add(source)
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            writes[node.id] += 1
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            writes[node.name] += 1
        elif isinstance(node, ast.alias):
            require(node.name != "*", "unresolved import")
            writes[node.asname or node.name.split(".")[0]] += 1
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
            writes[node.name] += 1
        elif isinstance(node, ast.MatchMapping) and node.rest:
            writes[node.rest] += 1
        elif isinstance(node, ast.Global):
            writes.update(node.names)
        elif isinstance(node, (ast.Attribute, ast.Subscript)) and isinstance(
            node.ctx, (ast.Del, ast.Store)
        ):
            if target := _root(node):
                modified.add(target)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in MUTATORS and (target := _root(node.func.value)):
                modified.add(target)
    # Follow simple aliases back to the original container, even if assigned in a helper.
    pending = list(modified)
    while pending:
        name = pending.pop()
        for other in aliases.get(name, ()):
            if other not in modified:
                modified.add(other)
                pending.append(other)
    writes.update(modified)
    result = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
            target = stmt.targets[0]
        elif isinstance(stmt, ast.AnnAssign) and stmt.value:
            target = stmt.target
        else:
            continue
        if isinstance(target, ast.Name) and target.id.isupper() and writes[target.id] == 1:
            result[target.id] = stmt
    return result, BUILTINS - writes.keys()


def _integer(node, limit):
    return isinstance(node, ast.Constant) and type(node.value) is int and 0 <= node.value <= limit


def _permitted(expr, known, functions, locals_=frozenset(), ordinal=None):
    """Finite data only. Reject unknown calls and unbounded or nested comprehensions."""

    def ok(arg):
        return _permitted(arg, known, functions, locals_, ordinal)

    if isinstance(expr, ast.Constant):
        value = expr.value
        return (
            value is None
            or type(value) is bool
            or _integer(expr, 2**128)
            or type(value) in (str, bytes)
            and len(value) <= 256
        )
    if isinstance(expr, ast.Name):
        return expr.id in known or expr.id in locals_
    if isinstance(expr, (ast.Tuple, ast.List)):
        return len(expr.elts) <= MAX_ITEMS and all(map(ok, expr.elts))
    if isinstance(expr, ast.Dict):
        return len(expr.keys) <= MAX_ITEMS and all(map(ok, expr.keys + expr.values))
    if isinstance(expr, ast.Subscript) and isinstance(expr.value, ast.Name) and ok(expr.value):
        bounds = expr.slice
        return _integer(bounds, MAX_ITEMS) or (
            isinstance(bounds, ast.Slice)
            and bounds.step is None
            and all(x is None or _integer(x, MAX_ITEMS) for x in (bounds.lower, bounds.upper))
        )
    if isinstance(expr, ast.Call) and not expr.keywords:
        fn = expr.func
        if isinstance(fn, ast.Attribute):
            return (
                fn.attr == "items"
                and not expr.args
                and isinstance(fn.value, ast.Name)
                and fn.value.id in known
            )
        if isinstance(fn, ast.Name) and fn.id in functions:
            return 1 <= len(expr.args) <= (4 if fn.id == "zip" else 1) and all(map(ok, expr.args))
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Pow):
        return _integer(expr.left, 65536) and (
            _integer(expr.right, 64)
            or isinstance(expr.right, ast.Name)
            and expr.right.id == ordinal
        )
    if not locals_ and isinstance(expr, (ast.ListComp, ast.DictComp)) and len(expr.generators) == 1:
        loop = expr.generators[0]
        if (
            loop.is_async
            or loop.ifs
            or not isinstance(loop.iter, (ast.Name, ast.Call))
            or not ok(loop.iter)
        ):
            return False
        targets = loop.target.elts if isinstance(loop.target, ast.Tuple) else [loop.target]
        if not all(isinstance(x, ast.Name) and x.id.islower() for x in targets):
            return False
        names = {x.id for x in targets}
        if len(names) != len(targets) or names & BUILTINS:
            return False
        index = None
        if (
            isinstance(loop.iter, ast.Call)
            and isinstance(loop.iter.func, ast.Name)
            and loop.iter.func.id == "enumerate"
            and len(targets) == 2
        ):
            index = targets[0].id
        outputs = [expr.key, expr.value] if isinstance(expr, ast.DictComp) else [expr.elt]
        return all(_permitted(n, known, functions, names, index) for n in outputs)
    return False


def _loads(tree):
    return {
        node.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id.isupper()
    }


def _module(repo, tree, program):
    """Match by the full extracted definitions, never by an unqualified function name."""
    paths = set()
    lines = program.split("\n")
    for fn in tree.body:
        if not isinstance(fn, ast.FunctionDef):
            continue
        code = "\n".join(lines[fn.lineno - 1 : fn.end_lineno])
        sha = digest(code.encode())
        hits = [c["path"] for c, *_ in repo.index if c["symbol"] == fn.name and c["sha256"] == sha]
        require(len(hits) == 1, "ambiguous source")
        paths.add(hits[0])
    require(len(paths) == 1, "ambiguous module")
    return ast.parse(repo.files[paths.pop()].decode())


def resolve(repo, program):
    """Require a unique, bounded, acyclic closure. Otherwise use the ordinary probe."""
    try:
        tree = ast.parse(program)
        needed = set().union(*(_loads(fn) for fn in tree.body if isinstance(fn, ast.FunctionDef)))
        if not needed:
            return Context()
        known, functions = _declared(_module(repo, tree, program))
        selected = {}
        while needed:
            name = needed.pop()
            node = known[name]
            deps = _loads(node.value)
            require(all(known[k].lineno < node.lineno for k in deps), "late binding")
            selected[name] = node
            require(len(selected) <= MAX_BINDINGS, "constant count limit")
            needed.update(deps - selected.keys())
        lines = []
        bindings = {}
        for key, node in sorted(selected.items(), key=lambda item: item[1].lineno):
            require(_permitted(node.value, bindings, functions), "unsupported expression")
            bindings[key] = f"{key} = {ast.unparse(node.value)}\n"
            lines.append(node.lineno)
        prefix = "".join(bindings.values())
        require(len(prefix.encode()) <= MAX_BYTES, "constant size limit")
        return Context(prefix, tuple(lines))
    except (ValueError, KeyError, RecursionError, SyntaxError, OverflowError):
        return Context()
