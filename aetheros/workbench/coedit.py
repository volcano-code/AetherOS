"""Atomic, parent-relative edits to a caller and one statically resolved callee."""

import ast
from collections import Counter
from difflib import unified_diff
from textwrap import dedent, indent

from aetheros.history import eleven_patch as policy, patch_v2, ten_patch
from aetheros.history.admission import require
from aetheros.history.snapshot import digest
from . import anchored


def check(before, after, cite):
    try:
        policy.check(before, after, cite)
    except ValueError as error:
        if str(error) != "unbound_local":
            raise
        # A leading, unchanged context manager may initialize variables used after it.
        # Preserve its effects verbatim and allow only direct, unconditional bindings.
        outer, old, _, args, _ = patch_v2._scope(before, cite)
        other, new, *_ = patch_v2._scope(after, cite)
        require(outer == other, "outside_function")
        first = int(isinstance(old[0], ast.Expr) and isinstance(old[0].value, ast.Constant))
        require(
            len(old) > first
            and len(new) > first
            and isinstance(old[first], ast.With)
            and all(
                ast.dump(a) == ast.dump(b)
                for a, b in zip(old[: first + 1], new[: first + 1], strict=True)
            ),
            "unbound_local",
        )
        context = old[first]
        require(
            all(
                isinstance(n, ast.Assign) and all(isinstance(t, ast.Name) for t in n.targets)
                for n in context.body
            ),
            "unbound_local",
        )
        bound = {t.id for n in context.body for t in n.targets}
        require(
            not any(
                isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n.id in bound
                for stmt in new[first + 1 :]
                for n in ast.walk(stmt)
            ),
            "unbound_local",
        )
        policy.guard(old[first + 1 :], new[first + 1 :], args | bound, ast.parse(before))
    a = ten_patch._function(before, cite)
    b = ten_patch._function(after, cite)
    require(
        a.end_lineno == cite["end"]
        and ast.get_docstring(a, clean=False) == ast.get_docstring(b, clean=False),
        "scope",
    )

    def restricted(fn):
        return Counter(
            ast.dump(n)
            for n in ast.walk(fn)
            if (isinstance(n, ast.Attribute) and n.attr.startswith("__"))
            or (isinstance(n, ast.Name) and n.id.startswith("__"))
            or isinstance(n, (ast.Dict, ast.Set, ast.List))
            and len(list(ast.iter_child_nodes(n))) > 3
        )

    require(not restricted(b) - restricted(a), "unsafe_lookup")


def source(repo, cite):
    text = repo.excerpt(cite)
    require(
        cite["revision"] == repo.revision and cite["sha256"] == digest(text.encode()),
        "stale citation",
    )
    return dedent(text)


def render(repo, sites, changes):
    """Validate independently against each original module, splice bottom up and compile together."""
    require(1 <= len(sites) <= 2 and changes and changes.keys() <= sites.keys(), "unknown site")
    edits = {}
    for label, code in changes.items():
        cite = sites[label]
        path = cite["path"]
        old = source(repo, cite)
        require(
            len(code.encode()) <= 5000 and len(code.splitlines()) <= len(old.splitlines()) + 10,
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


def apply(repo, sites, edits):
    grouped = {}
    for edit in edits:
        key = edit["at"]
        label, _, at = key.partition(":")
        require(label in sites and at.isdigit(), "invalid_anchor")
        new = anchored.clean(dict(at=at, new=edit["new"]))["new"]
        require(new.strip() and not any(c in new for c in ("\r", "\0", "\t")), "invalid_code")
        group = grouped.setdefault(label, {})
        require(int(at) not in group, "duplicate_anchor")
        group[int(at)] = new
    changes = {}
    for label, items in grouped.items():
        lines = source(repo, sites[label]).split("\n")
        for pos, new in sorted(items.items(), reverse=True):
            require(1 < pos <= len(lines), "line_range")
            pad = len(lines[pos - 1]) - len(lines[pos - 1].lstrip())
            code = policy.repair_indent(new, pad)
            lines[pos - 1] = indent(code, " " * pad)
        changes[label] = "\n".join(lines)
    return changes
