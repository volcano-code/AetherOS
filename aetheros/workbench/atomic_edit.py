"""Atomic Python edits on indexed, immutable Git snapshots. Never imports or runs the target."""

import ast
from collections import defaultdict
from difflib import unified_diff
import re
from textwrap import dedent, indent

from aetheros.history.snapshot import digest
from . import statement_edit
from .local_repository import SAFE
from .edit_policy import EditError, check, validate

VERSION = "R5-01.1"
LIMIT = 16384
OPERATIONS = ("replace", "before", "after", "delete", "header", "rewrite")


def parse(text):
    try:
        tree = ast.parse(text)
        compile(tree, "<candidate>", "exec", dont_inherit=True)
    except (SyntaxError, RecursionError, OverflowError, ValueError, TypeError) as exc:
        raise EditError("syntax", "compile_error") from exc
    return tree


def function(text):
    body = parse(text).body
    check(
        len(body) == 1
        and isinstance(body[0], (ast.FunctionDef, ast.AsyncFunctionDef))
        and not body[0].decorator_list
        and body[0].lineno == 1,
        "scope",
        "outside_function",
    )
    return body[0]


def sources(repo, sites):
    check(
        type(sites) is dict and 1 <= len(sites) <= 4 and set(sites) <= set("ABCD"), "scope", "sites"
    )
    seen = defaultdict(set)
    result = {}
    for key, site in sites.items():
        check(type(site) is dict and any(site == c for c, *_ in repo.index), "scope", "stale_site")
        path = site["path"]
        check(
            SAFE.fullmatch(path)
            and path in repo.files
            and not set(path.split("/")) & {"tests", "test"}
            and not path.split("/")[-1].startswith("test_"),
            "scope",
            "invalid_path",
        )
        raw = repo.excerpt(site)
        check(
            site["revision"] == repo.revision and site["sha256"] == digest(raw.encode()),
            "scope",
            "stale_site",
        )
        rows = set(range(site["start"], site["end"] + 1))
        check(not seen[path] & rows, "scope", "overlap")
        seen[path].update(rows)
        text = dedent(raw)
        check(function(text).end_lineno == len(text.split("\n")), "scope", "bad_range")
        result[key] = text
    check(len(seen) <= 2, "scope", "file_limit")
    return result


def anchors(text):
    spans = statement_edit.ranges(text)
    # An elif belongs to its owning if. A single-line header may be edited
    # separately, but its indented suite cannot be split by a replacement.
    lines = text.split("\n")
    return {
        at: span
        for at, span in spans.items()
        if not lines[span[0] - 1].lstrip().startswith("elif ")
    }


def _edits(original, edits):
    check(type(edits) is list and 1 <= len(edits) <= 12, "scope", "change_count")
    replacements = defaultdict(list)
    occupied = defaultdict(set)
    for item in edits:
        check(
            type(item) is dict
            and set(item) == {"at", "op", "new"}
            and all(type(v) is str for v in item.values()),
            "scope",
            "invalid_edit",
        )
        label, _, at = item["at"].partition(":")
        op, new = item["op"], item["new"].rstrip("\n")
        check(label in original and op in OPERATIONS, "scope", "unknown_operation")
        check(
            not any(c in new for c in "\t\r\x00")
            and len(new.encode()) <= 8192
            and (new == "" if op == "delete" else bool(new.strip())),
            "syntax",
            "invalid_text",
        )
        text = original[label]
        lines = text.split("\n")
        if op == "rewrite":
            check(item["at"] == label, "scope", "rewrite_target")
            start, end = 1, len(lines)
        else:
            spans = anchors(text)
            check(at in spans, "scope", "invalid_anchor")
            start, end = spans[at]
            line = lines[start - 1]
            margin = line[: len(line) - len(line.lstrip())]
            if op == "header":
                check(
                    line.rstrip().endswith(":")
                    and new.rstrip().endswith(":")
                    and "\n" not in new
                    and start < end,
                    "scope",
                    "invalid_header",
                )
                end = start
            new = indent(dedent(new), margin)
        rows = set(range(start, end + 1))
        check(not occupied[label] & rows, "scope", "overlap")
        occupied[label].update(rows)
        i, j = start - 1, end
        if op == "before":
            j = i
        if op == "after":
            i = j
        replacements[label].append((i, j, new.split("\n") if new else []))
    result = {}
    for label, changes in replacements.items():
        lines = original[label].split("\n")
        for i, j, rows in sorted(changes, reverse=True):
            lines[i:j] = rows
        result[label] = "\n".join(lines)
    return result


def _render(repo, sites, original, code):
    groups = defaultdict(list)
    for label, text in code.items():
        old, new = function(original[label]), function(text)
        site = sites[label]
        path = site["path"]
        validate(old, new, ast.parse(repo.files[path].decode()), site["symbol"].rpartition(".")[0])
        check(new.end_lineno == len(text.split("\n")), "scope", "trailing_text")
        source = repo.excerpt(site)
        margin = source[: len(source) - len(source.lstrip())]
        groups[path].append((site["start"] - 1, site["end"], indent(text, margin).split("\n"), new))
    modules = {}
    patches = []
    for path in sorted(groups):
        before = repo.files[path].decode()
        lines = before.split("\n")
        # Compare the full resulting tree to substitution of only the approved bodies.
        # This also catches changes to multi-line literals from method indentation.
        expected = parse(before)
        funcs = {
            n.lineno: n
            for n in ast.walk(expected)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        for i, j, rows, new in sorted(groups[path], reverse=True):
            old = funcs.get(i + 1)
            check(old and old.end_lineno == j and old.name == new.name, "scope", "bad_range")
            old.body = new.body
            lines[i:j] = rows
        after = "\n".join(lines)
        check(ast.dump(parse(after)) == ast.dump(expected), "scope", "module_drift")
        modules[path] = after.encode()
        patches.extend(
            unified_diff(before.splitlines(True), after.splitlines(True), "a/" + path, "b/" + path)
        )
    patch = "".join(patches)
    check(0 < len(patch.encode()) <= LIMIT, "scope", "diff_limit")
    return code, modules, patch


def render(repo, sites, edits):
    original = sources(repo, sites)
    return _render(repo, sites, original, _edits(original, edits))


HUNK = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: .*)?")


def from_diff(repo, sites, patch):
    """Read plain text Unified Diff with exact old/new coordinates, without git or a filesystem."""
    original = sources(repo, sites)
    check(
        type(patch) is str
        and 0 < len(patch.encode()) <= LIMIT
        and patch.endswith("\n")
        and not any(c in patch for c in "\x00\r"),
        "scope",
        "invalid_patch",
    )
    lines = patch[:-1].split("\n")
    changed = set()
    out = defaultdict(list)
    p = 0
    while p < len(lines):
        path = lines[p].removeprefix("--- a/")
        check(
            lines[p] == "--- a/" + path
            and lines[p + 1 : p + 2] == ["+++ b/" + path]
            and path not in changed
            and any(c["path"] == path for c in sites.values()),
            "scope",
            "invalid_path",
        )
        changed.add(path)
        owners = {
            i: k
            for k, c in sites.items()
            if c["path"] == path
            for i in range(c["start"] - 1, c["end"])
        }
        raw = repo.files[path].decode().split("\n")[:-1]
        pos = offset = 0
        p += 2
        check(p < len(lines) and lines[p].startswith("@@ "), "scope", "missing_hunk")
        while p < len(lines) and lines[p].startswith("@@ "):
            m = HUNK.fullmatch(lines[p])
            check(m and all(len(g or "") <= 8 for g in m.groups()), "scope", "invalid_hunk")
            left, n, right, count = [int(v or 1) for v in m.groups()]
            at = left - int(n > 0)
            check(
                pos <= at
                and at + n <= len(raw)
                and at + offset == right - int(count > 0)
                and n + count > 0,
                "scope",
                "hunk_offset",
            )
            for i in range(pos, at):
                if i in owners:
                    out[owners[i]].append(raw[i])
            pos = at
            p += 1
            while n or count:
                check(p < len(lines) and lines[p] and lines[p][0] in " +-", "scope", "invalid_hunk")
                op, text = lines[p][0], lines[p][1:]
                p += 1
                if op == "+":
                    key = owners.get(pos - 1)
                    check(key is not None and count > 0, "scope", "outside_function")
                    out[key].append(text)
                    offset += 1
                    count -= 1
                else:
                    check(n > 0 and raw[pos] == text, "scope", "stale_context")
                    if op == "-":
                        check(pos in owners, "scope", "outside_function")
                        offset -= 1
                    else:
                        check(count > 0, "scope", "invalid_count")
                        if pos in owners:
                            out[owners[pos]].append(text)
                        count -= 1
                    pos += 1
                    n -= 1
        for i in range(pos, len(raw)):
            if i in owners:
                out[owners[i]].append(raw[i])
        check(all(out[k] for k in set(owners.values())), "scope", "removed_function")
    code = {}
    for key, rows in out.items():
        text = "\n".join(rows)
        if text != repo.excerpt(sites[key]):
            raw = repo.excerpt(sites[key])
            margin = raw[: len(raw) - len(raw.lstrip())]
            check(indent(dedent(text), margin) == text, "scope", "indent_changed")
            code[key] = dedent(text)
    check({sites[k]["path"] for k in code} == changed, "scope", "empty_hunk")
    return _render(repo, sites, original, code)
