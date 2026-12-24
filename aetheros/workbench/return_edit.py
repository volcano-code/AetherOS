"""Narrow review of a final return following an unchanged try with terminating handlers."""
import ast
import difflib

from aetheros.history import eleven_patch, patch_v2, ten_patch
from aetheros.history.admission import require


def guaranteed(prefix):
    # At function scope a bare assignment on the success path must have run
    # if every handler exits. Never export branch-local or nested assignments.
    names = set()
    for stmt in prefix:
        if (isinstance(stmt, ast.Try) and stmt.handlers and not stmt.finalbody and not stmt.orelse
                and all(isinstance(h.body[-1], (ast.Return, ast.Raise)) for h in stmt.handlers)):
            for line in stmt.body:
                if isinstance(line, ast.Assign):
                    names.update(t.id for t in line.targets if isinstance(t, ast.Name))
    for stmt in prefix:
        for node in ast.walk(stmt):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Del):
                names.discard(node.id)
            elif isinstance(node, ast.ExceptHandler):
                names.discard(node.name)
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                names.difference_update(node.names)
    return names


def render(source, cite, edits):
    """Keep the frozen renderer as the fast path, including every non-scope rejection."""
    try:
        return eleven_patch.render(source, cite, edits)
    except ValueError as exc:
        if str(exc) != "unbound_local" or len(edits) != 1:
            raise
    edit, = edits
    text = source.decode()
    number = str(cite["end"])
    require(edit["at"] == str(cite["end"]-cite["start"]+1), "unbound_local")
    outer, before, _, args, _ = patch_v2._scope(text, cite)
    last = before[-1]
    require(isinstance(last, ast.Return) and last.lineno == cite["end"], "unbound_local")
    extra = guaranteed(before[:-1])
    require(extra, "unbound_local")
    _, labels = ten_patch.context(source, cite)
    change = dict(at=number, end=number, new=eleven_patch.repair_indent(edit["new"], last.col_offset))
    candidate = ten_patch._splice(text, cite, [change], labels)
    other, after, *_ = patch_v2._scope(candidate, cite)
    require(outer == other and isinstance(after[-1], ast.Return)
            and list(map(ast.dump, before[:-1])) == list(map(ast.dump, after[:-1])), "outside_return")
    # No new statements or bindings. Only grant names proven to be bound on
    # entry to the final expression. All original call and effect checks apply.
    eleven_patch.guard(before, after, args | extra, ast.parse(text))
    path = cite["path"]
    diff = "".join(difflib.unified_diff(text.splitlines(True), candidate.splitlines(True),
                                         "a/"+path, "b/"+path))
    require(len(diff.encode()) <= 16384, "diff_limit")
    return candidate.encode(), diff.encode(), [change]
