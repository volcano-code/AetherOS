"""Edit complete statements, including continuation lines, against immutable coordinates."""

import ast
from difflib import unified_diff
from aetheros.history import ten_patch, patch_v2
from textwrap import indent

from aetheros.history.admission import require
from . import anchored, long_edit


def ranges(text):
    """A range owns complete physical lines. Never split siblings on the same line."""
    lines = text.split("\n")
    fn = ast.parse(text).body[0]
    out = {}

    def visit(node):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            return
        if isinstance(node, ast.stmt):
            start, end = node.lineno, node.end_lineno
            prefix = lines[start - 1].encode()[: node.col_offset]
            suffix = lines[end - 1].encode()[node.end_col_offset :].strip()
            if not prefix.strip() and (not suffix or suffix.startswith(b"#")):
                out[str(start)] = (start, end)
        for child in ast.iter_child_nodes(node):
            visit(child)

    for stmt in fn.body[int(ast.get_docstring(fn) is not None) :]:
        visit(stmt)
    return out


def apply(repo, sites, edits):
    require(1 <= len(edits) <= 6, "change_count")
    groups = {}
    for edit in edits:
        label, sep, key = edit["at"].partition(":")
        require(sep and label in sites, "unknown site")
        text = long_edit.source(repo, sites[label])
        spans = ranges(text)
        require(key in spans, "invalid_anchor")
        start, end = spans[key]
        old = text.split("\n")[start - 1]
        margin = old[: len(old) - len(old.lstrip())]
        raw = anchored.clean(dict(at=key, new=edit["new"]))["new"]
        require(raw.strip() and not any(c in raw for c in ("\r", "\0", "\t")), "invalid_code")
        body = long_edit.policy.repair_indent(raw, len(margin))
        # A standalone condition may change the predicate, but never lose its suite.
        if end > start and len(body.splitlines()) == 1 and body.rstrip().endswith(":"):
            require(
                old.rstrip().endswith(":")
                and old.strip().split()[0] in ("if", "elif", "while", "for")
                and old.strip().split()[0] == body.strip().split()[0],
                "incomplete_block",
            )
            end = start
        groups.setdefault(label, []).append((start, end, indent(body, margin)))
    changes = {}
    for label, batch in groups.items():
        text = long_edit.source(repo, sites[label])
        lines = text.split("\n")
        boundary = len(lines) + 1
        for start, end, new in sorted(batch, reverse=True):
            require(end < boundary, "overlapping_edits")
            boundary = start
            lines[start - 1 : end] = new.split("\n")
        code = "\n".join(lines)
        if ast.dump(ast.parse(text)) != ast.dump(ast.parse(code)):
            changes[label] = code
    require(changes, "unchanged")
    return changes


def check(before, after, cite):
    try:
        long_edit.check(before, after, cite)
    except ValueError as exc:
        if str(exc) in {
            "expected one predicate",
            "not a filter",
            "expected disjunction",
            "not membership",
            "new dependency",
            "other changes",
            "bad scope",
        }:
            raise ValueError("protected_effect") from exc
        if str(exc) != "unsafe_lookup":
            raise
        # The general guard already passed. A large return mapping may retain
        # every key and value expression with only numeric unit conversions.
        old, new = (ten_patch._function(text, cite) for text in (before, after))
        require(
            isinstance(old.body[-1], ast.Return) and isinstance(new.body[-1], ast.Return),
            "unsafe_lookup",
        )
        left, right = old.body[-1].value, new.body[-1].value
        require(
            isinstance(left, ast.Dict)
            and isinstance(right, ast.Dict)
            and len(left.keys) == len(right.keys)
            and all(isinstance(k, ast.Constant) and type(k.value) is str for k in left.keys),
            "unsafe_lookup",
        )
        for idx, (a, b) in enumerate(zip(left.values, right.values, strict=True)):
            if ast.dump(a) == ast.dump(b):
                continue
            if (
                isinstance(b, ast.Call)
                and isinstance(b.func, ast.Name)
                and b.func.id in ("int", "float")
            ):
                require(
                    len(b.args) == 1
                    and not b.keywords
                    and b.func.id not in patch_v2._bindings(ast.parse(before))
                    and not any(
                        isinstance(n, ast.arg) and n.arg == b.func.id for n in ast.walk(old)
                    ),
                    "unsafe_lookup",
                )
                b = b.args[0]
            require(
                isinstance(b, ast.BinOp)
                and isinstance(b.op, (ast.Mult, ast.Div))
                and isinstance(b.right, ast.Constant)
                and type(b.right.value) in (float, int)
                and 0 < b.right.value <= 1000000
                and ast.dump(b.left) == ast.dump(a),
                "unsafe_lookup",
            )
            right.values[idx] = a
        require(ast.dump(old) == ast.dump(new), "unsafe_lookup")


def render(repo, sites, changes):
    """Validate independently against each original module, splice bottom up and compile together."""
    require(1 <= len(sites) <= 2 and changes and changes.keys() <= sites.keys(), "unknown site")
    edits = {}
    for label, code in changes.items():
        cite = sites[label]
        path = cite["path"]
        old = long_edit.source(repo, cite)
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
