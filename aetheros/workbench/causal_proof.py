"""Recover an unchanged model expression rejected at an exception join.

Limit the additional proof to a local conversion inside a try. No new
conversion, assignment target, attribute or exception handling is permitted.
"""

import ast
from copy import deepcopy
from difflib import unified_diff
from textwrap import indent

from . import atomic_edit as atom, causal_edit, causal_scope, edit_policy, reliable_edit
from .edit_policy import check


def _guarded(fn, module, line, new):
    assignments = [
        block.body[0]
        for block in fn.body
        if isinstance(block, ast.Try)
        and not block.orelse
        and not block.finalbody
        and len(block.body) == 1
        and block.body[0].lineno == line
    ]
    check(len(assignments) == 1, "scope", "invalid_anchor")
    original = assignments[0]
    check(
        isinstance(original, ast.Assign)
        and len(original.targets) == 1
        and isinstance(original.targets[0], ast.Name)
        and original.lineno == original.end_lineno
        and isinstance(original.value, ast.Call)
        and isinstance(original.value.func, ast.Name)
        and len(original.value.args) == 1
        and not original.value.keywords
        and isinstance(original.value.args[0], ast.Name)
        and isinstance(new, ast.IfExp),
        "scope",
        "conversion_shape",
    )
    call = original.value
    arg = call.args[0]
    test = new.test
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        test = test.operand
    check(
        isinstance(test, ast.Call)
        and isinstance(test.func, ast.Name)
        and test.func.id == "isinstance"
        and not test.keywords
        and len(test.args) == 2
        and ast.dump(test.args[0]) == ast.dump(arg)
        and isinstance(test.args[1], ast.Name)
        and sorted(map(ast.dump, (new.body, new.orelse))) == sorted(map(ast.dump, (call, arg))),
        "policy",
        "conversion_shape",
    )
    kind = test.args[1].id
    builtins = {"str", "bytes", "int", "float", "tuple", "list", "dict"}
    check(kind in builtins or kind == call.func.id, "policy", "unknown_type")
    params = {x.arg for x in ast.walk(fn.args) if isinstance(x, ast.arg)}
    local = params | edit_policy.prior.bindings(fn)
    protected = {"isinstance"} | ({kind} if kind in builtins else set())
    check(
        not (local | edit_policy._globals(module)) & protected
        and arg.id in params
        and call.func.id not in local,
        "policy",
        "shadowed_name",
    )
    return deepcopy(fn, {id(call): new})


def render(repo, sites, edits):
    """Re-check the whole function, the whole module, and the exact diff before execution."""
    sources = atom.sources(repo, sites)
    check(
        isinstance(edits, list)
        and len(edits) == 1
        and isinstance(edits[0], dict)
        and edits[0].get("op") == "replace",
        "scope",
        "change_count",
    )
    code = atom._edits(sources, edits)
    tag, number = edits[0]["at"].split(":")
    line = int(number)
    old, new = atom.function(sources[tag]), atom.function(code[tag])
    site = sites[tag]
    path = site["path"]
    before = repo.files[path].decode()
    module = atom.parse(before)
    stmts = [n for n in ast.walk(new) if isinstance(n, ast.Assign) and n.lineno == line]
    check(len(stmts) == 1, "scope", "invalid_anchor")
    expected = _guarded(old, module, line, stmts[0].value)
    check(ast.dump(expected) == ast.dump(new), "scope", "conversion_shape")
    # Re-run the full original policy. Its *only* permitted objection is
    # unbound_local. Then prove normal-path availability on both functions.
    causal_scope.definite(old, new, module, site["symbol"].rpartition(".")[0], line)
    causal_edit._defaults(old, new)
    start, end = site["start"], site["end"]
    originals = [
        n
        for n in ast.walk(module)
        if isinstance(n, ast.FunctionDef) and n.lineno == start and n.end_lineno == end
    ]
    check(len(originals) == 1 and ast.dump(originals[0]) == ast.dump(old), "scope", "bad_range")
    originals[0].body = new.body
    excerpt = repo.excerpt(site)
    lines = before.split("\n")
    lines[start - 1 : end] = indent(
        code[tag], excerpt[: len(excerpt) - len(excerpt.lstrip())]
    ).split("\n")
    after = "\n".join(lines)
    check(ast.dump(atom.parse(after)) == ast.dump(module), "scope", "module_drift")
    patch = "".join(
        unified_diff(before.splitlines(True), after.splitlines(True), "a/" + path, "b/" + path)
    )
    check(0 < len(patch.encode()) <= atom.LIMIT, "scope", "diff_limit")
    reliable_edit._roundtrip(before, after, path, patch)
    return code, {path: after.encode()}, patch


def build(repo, sites, sources, reply):
    edit, repairs = causal_edit.normalize(sources, reply)
    check(not repairs, "scope", "repaired_text")
    code, modules, diff = render(repo, sites, [edit])
    return dict(edits=[edit], code=code, modules=modules, diff=diff, repairs=["normal_assignment"])
