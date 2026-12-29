"""Prove a nested ordering change or a repeated guard after an early exit."""

import ast
from copy import deepcopy
from difflib import unified_diff
from textwrap import indent

from . import atomic_edit as atomic, causal_context, causal_edit, edit_policy, reliable_edit
from .edit_policy import check, EditError

PAIRS = {ast.Lt: ast.LtE, ast.Gt: ast.GtE, ast.LtE: ast.Lt, ast.GtE: ast.Gt}


def _minimum(expr, lengths):
    # The caller restricts input to expressions admitted by causal_context.
    # No truth about an iterable is inferred from a previous observation.
    if isinstance(expr, (ast.Tuple, ast.List)):
        return len(expr.elts)
    if isinstance(expr, ast.Name):
        return lengths.get(expr.id, 0)
    if isinstance(expr, ast.ListComp):
        return _minimum(expr.generators[0].iter, lengths)
    if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name):
        if expr.func.id in ("list", "tuple", "enumerate", "zip"):
            return min((_minimum(a, lengths) for a in expr.args), default=0)
    if isinstance(expr, ast.Subscript) and isinstance(expr.slice, ast.Slice):
        limit = _minimum(expr.value, lengths)
        start = expr.slice.lower.value if expr.slice.lower else 0
        stop = min(limit, expr.slice.upper.value) if expr.slice.upper else limit
        return max(0, stop - start)
    return 0


def lower_bound(prefix, name):
    lengths = {}
    for stmt in ast.parse(prefix).body:
        value = stmt.value
        # Never reuse a lazy iterator. It may have already been consumed.
        if isinstance(value, ast.Call) and getattr(value.func, "id", None) not in ("list", "tuple"):
            continue
        lengths[stmt.targets[0].id] = _minimum(value, lengths)
    return lengths.get(name, 0)


def _with_proof(fn, index):
    # Lexical checking only. Never render these abstract bindings into a patch.
    tree = deepcopy(fn)
    target = tree.body[index].target
    tree.body.insert(index + 1, ast.Assign(targets=[target], value=ast.Constant(None)))
    return tree


def _prove(old, new, module, owner, line, prefix):
    loops = [
        (i, n)
        for i, n in enumerate(old.body)
        if isinstance(n, ast.For) and any(c.lineno == line for c in n.body)
    ]
    check(len(loops) == 1, "policy", "unbound_local")
    index, loop = loops[0]
    check(isinstance(loop.iter, ast.Name) and not loop.orelse, "policy", "unbound_local")
    name = loop.iter.id
    check(lower_bound(prefix, name) > 0, "policy", "unbound_local")
    check(
        all(
            isinstance(n, (ast.Name, ast.Store, ast.List, ast.Tuple)) for n in ast.walk(loop.target)
        ),
        "policy",
        "unbound_local",
    )
    params = {n.arg for n in ast.walk(old.args) if isinstance(n, ast.arg)}
    known = (
        edit_policy._globals(module) | edit_policy.PURE | params | edit_policy.prior.bindings(old)
    )
    for n in ast.walk(old):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
            check(n.id in known, "policy", "unknown_name")
        check(
            not (isinstance(n, ast.Name) and n.id == name and n is not loop.iter)
            and not (isinstance(n, ast.arg) and n.arg == name)
            and not isinstance(n, (ast.Delete, ast.Global, ast.Nonlocal, ast.NamedExpr)),
            "policy",
            "unbound_local",
        )
    check(index < len(new.body), "scope", "predicate_drift")
    peer = new.body[index]
    check(isinstance(peer, ast.For), "policy", "unbound_local")
    branch = next(i for i, c in enumerate(loop.body) if c.lineno == line)
    before = loop.body[branch]
    check(branch < len(peer.body), "scope", "predicate_drift")
    after = peer.body[branch]
    for node in (before, after):
        check(
            isinstance(node, ast.If)
            and not node.orelse
            and len(node.body) == 1
            and isinstance(node.body[0], ast.Break)
            and isinstance(node.test, ast.Compare)
            and len(node.test.ops) == 1
            and isinstance(node.test.left, ast.Name)
            and isinstance(node.test.comparators[0], ast.Name),
            "policy",
            "unbound_local",
        )
    check(PAIRS.get(type(before.test.ops[0])) is type(after.test.ops[0]), "policy", "unbound_local")
    expected = deepcopy(old)
    expected.body[index].body[branch].test.ops[0] = after.test.ops[0]
    check(ast.dump(expected) == ast.dump(new), "scope", "predicate_drift")
    # Revalidate the two whole functions with only the proven target names added
    # to the loop exit. The existing signature, calls, effects and scope rules apply.
    edit_policy.validate(_with_proof(old, index), _with_proof(new, index), module, owner)


def _exit_view(fn, index):
    # Lexical analysis only. Entry is mandatory on normal continuation. A
    # literal allocation at the start cannot raise the suppressed exception.
    # The remaining body can be skipped; no names first set there escape.
    view = deepcopy(fn)
    block = view.body[index]
    first, *tail = block.body
    block.body = [ast.Pass()]
    view.body[index + 1 : index + 1] = [
        first,
        ast.If(test=ast.Constant(True), body=tail, orelse=[]),
    ]
    return view


def _postcondition(old, new, module, owner, line):
    """Only a pre-existing side-effect-free failure guard after a known suppress block."""
    points = [i for i, n in enumerate(old.body) if n.lineno == line and i > 0]
    check(len(points) == 1, "policy", "unbound_local")
    i = points[0] - 1
    block = old.body[i]
    check(
        isinstance(block, ast.With) and len(block.items) == 1 and not block.items[0].optional_vars,
        "policy",
        "unbound_local",
    )
    call = block.items[0].context_expr
    check(
        isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and call.func.id == "suppress"
        and len(call.args) == 1
        and isinstance(call.args[0], ast.Name)
        and not call.keywords
        and call.args[0].id
        in {"StopIteration", "KeyError", "IndexError", "LookupError", "ValueError"},
        "policy",
        "unbound_local",
    )
    args = {n.arg for n in ast.walk(old.args) if isinstance(n, ast.arg)}
    known = edit_policy._globals(module) | edit_policy.PURE | args | edit_policy.prior.bindings(old)
    known |= {n.name for n in ast.walk(old) if isinstance(n, ast.FunctionDef)}
    check(
        all(
            n.id in known
            for n in edit_policy._top(old)
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
        ),
        "policy",
        "unknown_name",
    )
    builtins = {"suppress", "len", call.args[0].id}
    imports = [
        n
        for n in module.body
        if isinstance(n, ast.ImportFrom) and n.module == "contextlib" and n.level == 0
        for x in n.names
        if x.name == "suppress" and not x.asname
    ]
    check(len(imports) == 1, "policy", "unbound_local")
    check(
        not any(
            (isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load) and n.id in builtins)
            or (
                isinstance(n, ast.alias)
                and (n.asname or n.name.split(".")[0]) in builtins
                and n not in imports[0].names
            )
            or (
                isinstance(
                    n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.ExceptHandler)
                )
                and n.name in builtins
            )
            for n in ast.walk(module)
        )
        and not builtins & args,
        "policy",
        "unbound_local",
    )
    first = block.body[0]
    check(
        isinstance(first, ast.Assign)
        and len(first.targets) == 1
        and isinstance(first.targets[0], ast.Name)
        and isinstance(first.value, (ast.List, ast.Tuple))
        and not first.value.elts,
        "policy",
        "unbound_local",
    )
    name = first.targets[0].id
    check(
        not any(
            isinstance(n, (ast.Delete, ast.NamedExpr, ast.Global))
            or (
                isinstance(n, ast.Name)
                and n.id == name
                and isinstance(n.ctx, ast.Store)
                and n is not first.targets[0]
            )
            or (isinstance(n, ast.ExceptHandler) and n.name == name)
            or (isinstance(n, ast.Nonlocal) and name in n.names)
            for n in ast.walk(old)
        ),
        "policy",
        "unbound_local",
    )
    guard = new.body[i + 1]
    check(
        isinstance(guard, ast.If)
        and not guard.orelse
        and len(guard.body) == 1
        and isinstance(guard.body[0], ast.Raise)
        and guard.body[0].cause is None
        and any(ast.dump(guard) == ast.dump(n) for n in block.body),
        "scope",
        "guard_drift",
    )
    condition = guard.test
    error = guard.body[0].exc
    check(
        isinstance(error, ast.Call)
        and isinstance(error.func, ast.Name)
        and error.func.id in edit_policy.PURE
        and error.func.id.endswith("Error")
        and error.func.id not in args
        and not error.keywords
        and all(isinstance(arg, ast.Constant) for arg in error.args),
        "policy",
        "protected_effect",
    )
    check(
        any(isinstance(n, ast.Name) and n.id == name for n in ast.walk(condition))
        and all(
            isinstance(
                n,
                (
                    ast.Name,
                    ast.Load,
                    ast.Constant,
                    ast.Compare,
                    ast.cmpop,
                    ast.BoolOp,
                    ast.boolop,
                    ast.UnaryOp,
                    ast.Not,
                ),
            )
            or (
                isinstance(n, ast.Call)
                and isinstance(n.func, ast.Name)
                and n.func.id == "len"
                and not n.keywords
                and len(n.args) == 1
                and isinstance(n.args[0], ast.Name)
                and n.args[0].id == name
            )
            for n in ast.walk(condition)
        ),
        "policy",
        "protected_effect",
    )
    expected = deepcopy(old)
    expected.body.insert(i + 1, guard)
    check(ast.dump(expected) == ast.dump(new), "scope", "predicate_drift")
    edit_policy.validate(_exit_view(old, i), _exit_view(new, i), module, owner)


def _boundary(repo, sites, edits):
    check(len(edits) == 1 and edits[0]["op"] in ("replace", "before"), "policy", "unbound_local")
    tag, _, line = edits[0]["at"].partition(":")
    original = atomic.sources(repo, sites)
    code = atomic._edits(original, edits)
    site = sites[tag]
    path = site["path"]
    before = repo.files[path].decode()
    module = atomic.parse(before)
    old = atomic.function(original[tag])
    new = atomic.function(code[tag])
    owner = site["symbol"].rpartition(".")[0]
    if edits[0]["op"] == "before":
        _postcondition(old, new, module, owner, int(line))
    else:
        scope = causal_context.resolve(repo, "\n".join(original[k] for k in sorted(original)))
        check(bool(scope.lines), "policy", "unbound_local")
        _prove(old, new, module, owner, int(line), scope.prefix)
    old_site = [
        n
        for n in ast.walk(module)
        if isinstance(n, ast.FunctionDef)
        and n.lineno == site["start"]
        and n.end_lineno == site["end"]
    ]
    check(len(old_site) == 1 and old_site[0].name == new.name, "scope", "bad_range")
    old_site[0].body = new.body
    snippet = repo.excerpt(site)
    lines = before.split("\n")
    margin = snippet[: len(snippet) - len(snippet.lstrip())]
    lines[site["start"] - 1 : site["end"]] = indent(code[tag], margin).split("\n")
    after = "\n".join(lines)
    check(ast.dump(module) == ast.dump(atomic.parse(after)), "scope", "module_drift")
    patch = "".join(
        unified_diff(before.splitlines(True), after.splitlines(True), "a/" + path, "b/" + path)
    )
    check(0 < len(patch.encode()) <= atomic.LIMIT, "scope", "diff_limit")
    reliable_edit._roundtrip(before, after, path, patch)
    return code, {path: after.encode()}, patch


def render(repo, sites, edits):
    try:
        return causal_edit.render(repo, sites, edits)
    except EditError as e:
        if e.code != "unbound_local":
            raise
        return _boundary(repo, sites, edits)


def build(repo, sites, sources, reply):
    try:
        return causal_edit.build(repo, sites, sources, reply)
    except EditError as e:
        if e.code != "unbound_local":
            raise
        edit, repairs = causal_edit.normalize(sources, reply)
        code, modules, diff = render(repo, sites, [edit])
        return dict(
            code=code,
            modules=modules,
            diff=diff,
            edits=[edit],
            repairs=[*repairs, "postcondition" if edit["op"] == "before" else "nonempty_for"],
        )
