"""Prove one nested ordering edit when a known data table always has a first item."""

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


def _boundary(repo, sites, edits):
    check(len(edits) == 1 and edits[0]["op"] == "replace", "policy", "unbound_local")
    tag, _, line = edits[0]["at"].partition(":")
    original = atomic.sources(repo, sites)
    code = atomic._edits(original, edits)
    site = sites[tag]
    path = site["path"]
    before = repo.files[path].decode()
    module = atomic.parse(before)
    old = atomic.function(original[tag])
    new = atomic.function(code[tag])
    scope = causal_context.resolve(repo, "\n".join(original[k] for k in sorted(original)))
    check(bool(scope.lines), "policy", "unbound_local")
    _prove(old, new, module, site["symbol"].rpartition(".")[0], int(line), scope.prefix)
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
            code=code, modules=modules, diff=diff, edits=[edit], repairs=[*repairs, "nonempty_for"]
        )
