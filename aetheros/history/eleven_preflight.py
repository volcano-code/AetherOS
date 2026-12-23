"""Post-run static diagnostic for pre-existing global counter increments.

This module is separate from the frozen editor. It never executes a candidate
or approves a patch. The exception to local definite assignment is limited to
unchanged counter statements with the same enclosing control flow.
"""
import ast
from copy import copy
import symtable

from . import eleven_patch as editor
from .admission import require


def _globals(body):
    return {name for stmt in editor._ordinary(body) if isinstance(stmt, ast.Global)
            for name in stmt.names}


def _dependencies(text, cite):
    """Look up globals in the selected function, including nested expression scopes."""
    table = symtable.symtable(text, "<preflight>", "exec")
    for name in cite["symbol"].split("."):
        options = [s for s in table.get_children() if s.get_name() == name]
        if len(options) != 1:
            options = [s for s in options if s.get_lineno() == cite["function_start"]]
        require(len(options) == 1, "ambiguous_scope")
        table = options[0]

    def collect(scope):
        for symbol in scope.get_symbols():
            if symbol.is_global() and symbol.is_referenced():
                yield symbol.get_name()
        for child in scope.get_children():
            yield from collect(child)

    return set(collect(table))


def _touches(node, names):
    if isinstance(node, ast.Global):
        return bool(names.intersection(node.names))
    if isinstance(node, ast.Name):
        return node.id in names
    # Some forms of implicit binding are stored as strings instead of Name nodes.
    if isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar, ast.FunctionDef,
                         ast.AsyncFunctionDef, ast.ClassDef)):
        return node.name in names
    if isinstance(node, ast.alias):
        return (node.asname or node.name.split(".")[0]) in names
    if isinstance(node, ast.MatchMapping):
        return node.rest in names
    return False


def _protected(body, names):
    """Keep statement positions and branch headers, ignoring unrelated trailing logic."""
    result = []
    for index, stmt in enumerate(body):
        if not any(_touches(n, names) for n in ast.walk(stmt)):
            continue
        header = copy(stmt)
        branches = []
        for field in ("body", "orelse", "finalbody"):
            block = getattr(stmt, field, None)
            if isinstance(block, list):
                branches.append((field, _protected(block, names)))
                setattr(header, field, [])
        # An unchanged increment after a newly inserted early exit is not the
        # same effect. Keep its entire entry path, even for same-length edits.
        writes = any(isinstance(n, ast.Name) and n.id in names and isinstance(n.ctx, ast.Store)
                     for n in ast.walk(stmt))
        prefix = [ast.dump(n) for n in body[:index]] if writes else []
        result.append((index, prefix, ast.dump(header), branches))
    return result


def _counters(body, names):
    """Only fixed integer increments and decrements qualify for this diagnostic."""
    targets = set()
    for n in editor._ordinary(body):
        if isinstance(n, ast.AugAssign) and isinstance(n.target, ast.Name) and n.target.id in names:
            require(isinstance(n.op, (ast.Add, ast.Sub)) and isinstance(n.value, ast.Constant)
                    and type(n.value.value) is int and n.value.value > 0, "unsupported_counter")
            targets.add(n.target)
    require({n.id for n in targets} == names, "unsupported_counter")
    for n in editor._ordinary(body):
        if isinstance(n, ast.Name) and n.id in names and not isinstance(n.ctx, ast.Load):
            require(n in targets, "unsupported_counter")


def check(text, candidate, cite):
    """Raise ValueError on a disallowed change using the frozen checker's interface."""
    outer, before, _, args, _ = editor.patch_v2._scope(text, cite)
    other, after, *_ = editor.patch_v2._scope(candidate, cite)
    require(outer == other and ast.get_docstring(ast.Module(body=before, type_ignores=[]), clean=False)
            == ast.get_docstring(ast.Module(body=after, type_ignores=[]), clean=False), "outside_function")
    tree = ast.parse(text)
    names = _globals(before)
    require(names == _globals(after), "global_scope")
    if names:
        _counters(before, names)
        require(_protected(before, names) == _protected(after, names), "global_effect")
        allowed = editor.BUILTINS - editor.patch_v2._bindings(tree)
        require(_dependencies(candidate, cite) <= _dependencies(text, cite) | allowed, "global_dependency")
    # Only now can the lexical check treat these exact counters as already bound.
    editor.guard(before, after, args | names, tree)
