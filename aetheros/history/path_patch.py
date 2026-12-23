"""Repair source by literal anchors on executed paths. Model output is data only."""
import ast
from collections import Counter
import difflib
import re
from textwrap import dedent

from . import pair_edit, patch_v2, patch_v4, ten_patch
from .admission import require

SAFE_CALLS = ten_patch.BUILTINS | {"any", "all", "type", "ord", "chr", "divmod", "sorted",
                                   "isinstance", "issubclass", "repr", "slice", "frozenset",
                                   "reversed", "sum", "pow", "enumerate", "KeyError"}
PURE = ten_patch.METHODS | set("""
    startswith endswith removesuffix removeprefix ljust rjust title rfind rsplit splitlines
    format_map encode decode keys index values count casefold lstrip rstrip upper lower get
    normpath isabs abspath join dirname basename splitext relpath isdigit isalpha isnumeric
    isdecimal is_integer isspace isupper islower isalnum startswith endswith fullmatch
    groups group match findall search sub subn escape loads dumps isoformat
    ones zeros arange full empty new_ones new_zeros unsqueeze squeeze flatten view
    view_as flip resize crop reshape pad to clone copy get size detach cpu float double int
    clamp clip round permute repeat expand transpose swapaxes movedim concatenate stack
    ceil floor sqrt sin cos log exp pow isclose norm abs square ones_like zeros_like
    argmax min max sum mean std median numel new_full clamp_min clamp_max contiguous
""".split())
FIELDS = PURE | {"path", "JSONDecodeError", "float16", "float32", "int32", "int64", "shape",
                 "ndim", "device", "dtype", "size", "width", "height", "channels", "text", "value",
                 "name", "type", "content", "message", "data", "args", "flags", "index"}
SENSITIVE = {"open", "eval", "exec", "compile", "input", "__import__", "getattr", "setattr",
             "delattr", "globals", "locals", "vars", "system", "popen", "run", "read", "write",
             "unlink", "remove", "mkdir", "walk", "exit", "quit", "connect", "request"}


def _find(lines, begin, end, old, new):
    """Resolve only one exact reference in the authorized function, never a fuzzy global replace."""
    require(all(isinstance(x, str) and x.strip() and len(x.encode()) <= 3072
                and not re.search(r"[\x00-\x09\x0b-\x1f\x7f\x85\u2028\u2029]", x)
                for x in (old, new)), "invalid_code")
    source = dedent(old.strip("\n")).strip()
    code = dedent(new.strip("\n")).rstrip()
    count = len(source.splitlines())
    matches = []
    for first in range(begin-1, end-count+1):
        chunk = lines[first:first+count]
        if dedent("\n".join(chunk)).strip() == source:
            matches.append((first+1, first+count, code))
    if not matches and count == 1 and "\n" not in code:
        for i in range(begin-1, end):
            if lines[i].strip().startswith("#") or source not in lines[i]:
                continue
            require(lines[i].count(source) == 1, "ambiguous_anchor")
            matches.append((i+1, i+1, lines[i].replace(source, code.strip()).strip()))
    require(len(matches) == 1, "ambiguous_anchor" if matches else "anchor_not_found")
    start, last, value = matches[0]
    return dict(at=str(start), end=str(last), new=value)


def _sensitive(nodes):
    result = Counter()
    for n in nodes:
        if isinstance(n, ast.Call):
            name = getattr(n.func, "id", getattr(n.func, "attr", None))
            if name in SENSITIVE or (name and name.startswith("__")):
                result[ast.dump(n)] += 1
    return result


def _guard(original, updated, args, tree):
    a, loads, stores, calls, fixed, writes = ten_patch._facts(original)
    b, names, assigned, new_calls, immutable, mutations = ten_patch._facts(updated)
    require(fixed == immutable and writes == mutations and _sensitive(a) == _sensitive(b),
            "protected_effect")
    require(not patch_v4._same(original, updated), "unchanged")
    require(len(b) <= 3*len(a)+50, "excessive_change")
    allowed = SAFE_CALLS - patch_v2._bindings(tree)
    imports = {n.asname or n.name.split(".")[0] for stmt in tree.body
               if isinstance(stmt, (ast.Import, ast.ImportFrom)) for n in stmt.names}
    known = args | loads | stores | (imports & {"os", "math", "re", "json", "np", "torch", "sys"})
    require(not (names - known - assigned - allowed) and not (assigned-stores-args) & (loads | SAFE_CALLS),
            "unknown_or_shadowed_name")
    attrs = {n.attr for n in a if isinstance(n, ast.Attribute)}
    for name in assigned-known:
        first = min(n.lineno for n in b if isinstance(n, ast.Name) and n.id == name and isinstance(n.ctx, ast.Store))
        require(not any(isinstance(n, ast.Name) and n.id == name and isinstance(n.ctx, ast.Load)
                        and n.lineno <= first for n in b), "unbound_local")
    for n in b:
        if isinstance(n, ast.Attribute):
            require(n.attr in attrs or n.attr in FIELDS, "unknown_attribute")
        if isinstance(n, ast.Call):
            fn = n.func
            if isinstance(fn, ast.Name) and fn.id in allowed:
                continue
            if isinstance(fn, ast.Attribute) and fn.attr in PURE:
                continue
            require(new_calls[ast.dump(fn)] <= calls[ast.dump(fn)], "new_call")

    def loops(nodes):
        return Counter(ast.dump(n.test if isinstance(n, ast.While) else n.iter)
                       for n in nodes if isinstance(n, (ast.While, ast.For, ast.AsyncFor, ast.comprehension)))
    require(not (loops(b)-loops(a)), "new_iteration")


def render(source, cite, edits):
    try:
        text, _, _ = pair_edit._validate(source, cite)
        _, labels = ten_patch.context(source, cite)
        changes = []
        for item in edits:
            require(item.keys() == {"find", "replace"}, "unknown_fields")
            changes.append(_find(text.split("\n"), int(labels[0]), cite["end"], item["find"], item["replace"]))
        candidate = ten_patch._splice(text, cite, changes, labels)
        outer, old, _, args, _ = patch_v2._scope(text, cite)
        modified, new, *_ = patch_v2._scope(candidate, cite)
        require(outer == modified and ast.get_docstring(ast.Module(body=old, type_ignores=[]), clean=False)
                == ast.get_docstring(ast.Module(body=new, type_ignores=[]), clean=False), "outside_function")
        _guard(old, new, args, ast.parse(text))
        path = cite["path"]
        diff = "".join(difflib.unified_diff(text.splitlines(True), candidate.splitlines(True),
                                             "a/" + path, "b/" + path))
        require(len(diff.encode()) <= 16384, "diff_limit")
        return candidate.encode(), diff.encode(), changes
    except (SyntaxError, OverflowError, RecursionError, UnicodeError):
        raise ValueError("compile_error") from None
