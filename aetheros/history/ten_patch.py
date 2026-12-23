"""Function-level branch map and atomic, parent-relative Python edits.

Static checks constrain the change. Never execute generated Python in the host.
"""
import ast
from collections import Counter
import difflib
import re
from textwrap import dedent, indent

from . import pair_edit, patch_v2, patch_v4
from .admission import require

MAX_CHANGES = 4
BUILTINS = frozenset(("abs bool bytes dict enumerate float int isinstance len list max min range "
                      "round set sorted str sum tuple zip any all reversed next iter map filter "
                      "ValueError TypeError IndexError RuntimeError Exception").split())
METHODS = frozenset(("split splitlines rsplit partition rpartition replace strip lstrip rstrip join lower "
                     "upper casefold startswith endswith get items keys values copy count index find "
                     "isalpha isdigit isdecimal is_integer clamp clip round ceil floor reshape view "
                     "transpose movedim unsqueeze squeeze expand repeat permute to float long int bool "
                     "size dim numel contiguous clone detach astype mean sum abs min max cat stack "
                     "where ones_like zeros_like full_like isnan isinf nan_to_num isfinite "
                     "sub match search fullmatch group groups").split())
PROTECTED = (ast.Import, ast.ImportFrom, ast.With, ast.AsyncWith, ast.Global, ast.Nonlocal,
             ast.Lambda, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef, ast.NamedExpr,
             ast.Await, ast.YieldFrom, ast.Yield, ast.Delete)


def _function(text, cite):
    module = ast.parse(text)
    owner, _, name = cite["symbol"].rpartition(".")
    scopes = [module] if not owner else [c for c in module.body if isinstance(c, ast.ClassDef)
                                         and c.name == owner]
    candidates = [fn for scope in scopes for fn in scope.body if isinstance(fn, pair_edit._FUNCTION)
                  and fn.name == name and fn.lineno == cite["function_start"]]
    require(len(candidates) == 1, "ambiguous_function")
    return candidates[0]


def context(source, cite):
    """Explicitly connect each exit with its controlling branches, including early returns."""
    text, excerpt, _ = pair_edit._validate(source, cite)
    fn = _function(text, cite)
    require(fn.lineno == cite["start"] and fn.end_lineno == cite["end"], "incomplete_function")
    first = int(ast.get_docstring(fn, clean=False) is not None)
    require(len(fn.body) > first and fn.body[first].lineno > fn.lineno, "no_editable_body")
    exits, branches, lines = [], [], text.split("\n")

    def walk(block, path):
        previous = []
        for stmt in block:
            current = path + previous
            if isinstance(stmt, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
                exits.append([stmt.lineno, type(stmt).__name__, current[-5:]])
            if isinstance(stmt, ast.If):
                tag = str(stmt.lineno)
                branches.append(stmt.lineno)
                walk(stmt.body, current + [tag+"T"])
                walk(stmt.orelse, current + [tag+"F"])
                if isinstance(stmt.body[-1], (ast.Return, ast.Raise, ast.Break, ast.Continue)):
                    previous.append(tag+"F")
            elif isinstance(stmt, (ast.Try, ast.TryStar)):
                walk(stmt.body, current + ["try"+str(stmt.lineno)])
                for handler in stmt.handlers:
                    walk(handler.body, current + ["except"+str(handler.lineno)])
                walk(stmt.orelse, current + ["else"])
                walk(stmt.finalbody, current + ["finally"])
            elif isinstance(stmt, ast.Match):
                for case in stmt.cases:
                    walk(case.body, current + ["case"+str(case.pattern.lineno)])
            elif isinstance(stmt, (ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith)):
                walk(stmt.body, current + [type(stmt).__name__+str(stmt.lineno)])
                walk(getattr(stmt, "orelse", []), current + ["else"])

    walk(fn.body, [])
    editable = [str(i) for i in range(fn.body[first].lineno, fn.end_lineno+1)
                if lines[i-1].strip() and not lines[i-1].lstrip().startswith("#")]
    require(editable, "empty_body")
    return dict(symbol=cite["symbol"], lines=patch_v4.numbered(cite, excerpt),
                exits=exits[:12], branches=branches[:12]), editable


def _id(node):
    return ast.dump(node, include_attributes=False)


def _facts(body):
    nodes = [node for stmt in body for node in ast.walk(stmt)]
    names = {n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    bindings = {n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    calls = Counter(_id(n.func) for n in nodes if isinstance(n, ast.Call))
    fixed = Counter(_id(n) for n in nodes if isinstance(n, PROTECTED))
    writes = Counter(_id(n) for n in nodes if isinstance(n, (ast.Attribute, ast.Subscript))
                     and isinstance(n.ctx, (ast.Store, ast.Del)))
    return nodes, names, bindings, calls, fixed, writes


def _check(old, new, args, full):
    old_nodes, loads, stores, calls, fixed, writes = _facts(old)
    nodes, read, assigned, invoked, immutable, updated = _facts(new)
    require(fixed == immutable and writes == updated, "protected_effect")
    require(not patch_v4._same(old, new), "duplicate_ast")
    require(len(nodes) <= 3*len(old_nodes)+40, "excessive_change")
    known = args | loads | stores
    safe = BUILTINS - patch_v2._bindings(full)
    require(not (read - known - assigned - safe), "undefined_name")
    # A new local may not mask an existing external name or parameter.
    require(not (assigned - stores) & (args | loads | BUILTINS), "shadowed_name")
    attrs = {n.attr for n in old_nodes if isinstance(n, ast.Attribute)}
    for n in nodes:
        if isinstance(n, ast.Attribute):
            require(n.attr in attrs or n.attr in METHODS or n.attr in {"shape", "dtype", "device", "ndim"},
                    "unknown_attribute")
        if isinstance(n, ast.Call):
            fn = n.func
            if isinstance(fn, ast.Name) and fn.id in safe:
                continue
            if isinstance(fn, ast.Attribute) and fn.attr in METHODS:
                continue
            require(invoked[_id(fn)] <= calls[_id(fn)], "new_call")
        if isinstance(n, ast.Constant):
            require(not isinstance(n.value, (str, bytes)) or len(n.value) <= 4096, "long_literal")
    # Existing loops keep the same iteration source. A new unbounded loop is never a repair.
    def loops(items):
        return Counter(_id(n.test if isinstance(n, ast.While) else n.iter)
                       for n in items if isinstance(n, (ast.While, ast.For, ast.AsyncFor, ast.comprehension)))
    require(not loops(nodes) - loops(old_nodes), "new_iteration")
    # Detect obvious reads before a new local's first assignment, even if parsing succeeds.
    for name in (assigned - known):
        first = min(n.lineno for n in nodes if isinstance(n, ast.Name) and n.id == name
                    and isinstance(n.ctx, ast.Store))
        require(not any(isinstance(n, ast.Name) and n.id == name and isinstance(n.ctx, ast.Load)
                        and n.lineno <= first for n in nodes), "unbound_local")


def _splice(text, cite, changes, editable):
    require(type(changes) is list and 1 <= len(changes) <= MAX_CHANGES, "change_count")
    lines = text.split("\n")
    ranges = []
    for change in changes:
        require(type(change) is dict and change.keys() == {"at", "end", "new"}
                and all(type(v) is str for v in change.values())
                and change["at"] in editable and change["end"] in editable, "line_range")
        start, end = int(change["at"]), int(change["end"])
        require(cite["start"] <= start <= end <= cite["end"], "line_range")
        code = change["new"]
        require(0 < len(code.encode()) <= 3072 and code.strip() and len(code.splitlines()) <= 40
                and not re.search(r"[\x00-\x09\x0b-\x1f\x7f\x85\u2028\u2029]", code)
                and not re.search(r"(?m)^\s*(?:\d+\s*\||```|#)", code), "invalid_code")
        anchor = lines[start-1]
        require("\t" not in anchor, "tabs")
        margin = anchor[:len(anchor)-len(anchor.lstrip(" "))]
        replacement = indent(dedent(code.strip("\n")).rstrip(), margin).split("\n")
        ranges.append((start, end, replacement))
    boundary = cite["end"]+1
    for start, end, replacement in sorted(ranges, reverse=True):
        require(end < boundary, "overlap")
        lines[start-1:end] = replacement
        boundary = start
    return "\n".join(lines)


def render(source, cite, changes):
    """Validate one complete module after all ranges are spliced against original offsets."""
    try:
        text, _, _ = pair_edit._validate(source, cite)
        _, editable = context(source, cite)
        candidate = _splice(text, cite, changes, editable)
        outer, old, _, args, _ = patch_v2._scope(text, cite)
        modified, new, *_ = patch_v2._scope(candidate, cite)
        require(outer == modified, "outside_function")
        require(ast.get_docstring(ast.Module(body=old, type_ignores=[]), clean=False)
                == ast.get_docstring(ast.Module(body=new, type_ignores=[]), clean=False), "docstring_changed")
        _check(old, new, args, ast.parse(text))
        path = cite["path"]
        diff = "".join(difflib.unified_diff(text.splitlines(True), candidate.splitlines(True),
                                             "a/" + path, "b/" + path))
        require(len(diff.encode()) <= 16384, "diff_limit")
        return candidate.encode(), diff.encode()
    except (SyntaxError, OverflowError, RecursionError, UnicodeError):
        raise ValueError("compile_error") from None
