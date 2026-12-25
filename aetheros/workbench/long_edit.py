"""Bounded multi-statement replacements on original source coordinates."""

import ast
from difflib import unified_diff
from textwrap import indent

from aetheros.history import patch_v2, ten_patch
from aetheros.history.admission import require
from . import anchored, coedit
from .coedit import source, policy


def guarded_filter(original, candidate):
    """Only allow an empty-container exception to an existing membership predicate."""
    before, after = ast.parse(original), ast.parse(candidate)
    compile(after, "<review>", "exec", dont_inherit=True)
    fn = before.body[0]
    params = {arg.arg for arg in fn.args.args + fn.args.posonlyargs}
    require(len(after.body) == 1 and isinstance(fn, ast.FunctionDef), "bad scope")
    lambdas = [node for node in ast.walk(after) if isinstance(node, ast.Lambda)]
    require(len(lambdas) == 1, "expected one predicate")
    predicate = lambdas[0]
    require(
        any(
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id == "filter"
            and len(n.args) == 2
            and n.args[0] is predicate
            for n in ast.walk(after)
        ),
        "not a filter",
    )
    expr = predicate.body
    require(
        isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.Or) and len(expr.values) == 2,
        "expected disjunction",
    )
    membership, empty = expr.values
    require(
        isinstance(membership, ast.Compare)
        and len(membership.ops) == 1
        and isinstance(membership.ops[0], ast.In)
        and isinstance(membership.comparators[0], ast.Name),
        "not membership",
    )
    name = membership.comparators[0].id
    require(
        isinstance(empty, ast.UnaryOp)
        and isinstance(empty.op, ast.Not)
        and isinstance(empty.operand, ast.Name)
        and empty.operand.id == name
        and name in params
        and not any(isinstance(n, ast.arg) and n.arg == name for n in ast.walk(predicate.args)),
        "new dependency",
    )
    predicate.body = membership
    require(ast.dump(before) == ast.dump(after), "other changes")


def check(before, after, cite):
    try:
        coedit.check(before, after, cite)
    except ValueError as error:
        if str(error) != "protected_effect":
            raise
        # Recompare the whole enclosing module; no other effects or imports may move.
        outer, *_ = patch_v2._scope(before, cite)
        updated, *_ = patch_v2._scope(after, cite)
        require(
            outer == updated and "filter" not in patch_v2._bindings(ast.parse(before)),
            "outside_function",
        )
        old, new = (ten_patch._function(s, cite) for s in (before, after))
        require(old.end_lineno == cite["end"], "scope")
        guarded_filter(ast.unparse(old), ast.unparse(new))


def render(repo, sites, changes):
    """Validate independently against each original module, splice bottom up and compile together."""
    require(1 <= len(sites) <= 2 and changes and changes.keys() <= sites.keys(), "unknown site")
    edits = {}
    for label, code in changes.items():
        cite = sites[label]
        path = cite["path"]
        old = source(repo, cite)
        require(
            len(code.encode()) <= 8192 and len(code.splitlines()) <= len(old.splitlines()) + 40,
            "edit limit",
        )
        require(
            len(ast.parse(code).body) == 1
            and ast.dump(ast.parse(old)) != ast.dump(ast.parse(code)),
            "unchanged",
        )
        snippet = repo.excerpt(cite)
        prefix = snippet[: len(snippet) - len(snippet.lstrip())]
        replacement = indent(code, prefix).split("\n")
        original = repo.files[path].decode()
        lines = original.split("\n")
        start, end = cite["start"] - 1, cite["end"]
        lines[start:end] = replacement
        check(original, "\n".join(lines), cite)
        edits.setdefault(path, []).append((start, end, replacement))
    modules = {}
    patch = []
    for path in sorted(edits):
        original = repo.files[path].decode()
        lines = original.split("\n")
        limit = len(lines)
        for start, end, replacement in sorted(edits[path], reverse=True):
            require(end <= limit, "overlap")
            lines[start:end] = replacement
            limit = start
        updated = "\n".join(lines)
        compile(updated, "<proposal>", "exec", dont_inherit=True)
        modules[path] = updated.encode()
        patch.extend(
            unified_diff(
                original.splitlines(True), updated.splitlines(True), "a/" + path, "b/" + path
            )
        )
    diff = "".join(patch)
    require(0 < len(diff.encode()) <= 16384, "diff limit")
    return modules, diff


def spans(text):
    fn = ast.parse(text).body[0]
    out = {}
    for stmt in ast.walk(fn):
        if not isinstance(stmt, ast.stmt) or stmt is fn or stmt.lineno <= 1:
            continue
        if stmt is fn.body[0] and ast.get_docstring(fn) is not None:
            continue
        out[str(stmt.lineno)] = (stmt.lineno, stmt.lineno)
        if 0 < stmt.end_lineno - stmt.lineno < 24:
            out[f"{stmt.lineno}-{stmt.end_lineno}"] = (stmt.lineno, stmt.end_lineno)
    return out


def apply(repo, sites, edits):
    require(1 <= len(edits) <= 6, "change_count")
    groups = {}
    for item in edits:
        label, _, key = item["at"].partition(":")
        require(label in sites, "unknown site")
        text = source(repo, sites[label])
        allowed = spans(text)
        require(key in allowed, "invalid_anchor")
        start, end = allowed[key]
        new = anchored.clean(dict(at=str(start), new=item["new"]))["new"]
        require(new.strip() and not any(c in new for c in ("\r", "\0", "\t")), "invalid_code")
        groups.setdefault(label, []).append((start, end, new))
    result = {}
    for label, batch in groups.items():
        text = source(repo, sites[label])
        lines = text.split("\n")
        boundary = len(lines) + 1
        for start, end, new in sorted(batch, reverse=True):
            require(end < boundary, "overlapping_edits")
            boundary = start
            old = lines[start - 1]
            margin = old[: len(old) - len(old.lstrip())]
            body = policy.repair_indent(new, len(margin))
            lines[start - 1 : end] = indent(body, margin).split("\n")
        code = "\n".join(lines)
        if ast.dump(ast.parse(text)) != ast.dump(ast.parse(code)):
            result[label] = code
    require(result, "unchanged")
    return result
