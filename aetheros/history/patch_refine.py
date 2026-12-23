"""Post-freeze development editor. Never invent code or use execution as a validator.

The four extensions match a single change in one function. A keyword addition
may be inside a single existing conditional.
These are syntactic constraints, not a guarantee about dynamic Python dispatch.
Candidates still need approval and isolated execution.
"""

import ast
import difflib
import math
import re
from textwrap import indent

from . import pair_edit, patch_v2, patch_v3, patch_v4
from .admission import require
from .patch_v4 import _same


def _target(stmt):
    if (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)):
        return stmt.targets[0].id
    return None


def _named(node, name):
    return isinstance(node, ast.Name) and node.id == name


def _literal(node):
    return (isinstance(node, ast.Constant) and type(node.value) is str
            and 0 < len(node.value) <= 64 and node.value.isprintable())


def _map_strings(old, new, index, fn):
    count = len(new) - len(old)
    require(index > 0 and count in (1, 2) and _same(old[index:], new[index+count:]),
            "scope_change")
    prev = old[index-1]
    name = _target(prev)
    params = fn.args
    require(name and any(arg.arg == name and _named(arg.annotation, "str")
                         for arg in (*params.posonlyargs, *params.args, *params.kwonlyargs)),
            "not_string_parameter")
    # The original normalization must still feed the added literal mapping.
    for stmt in old[:index]:
        if name not in patch_v2._bindings(stmt):
            continue
        require(_target(stmt) == name and isinstance(stmt.value, ast.Call)
                and isinstance(stmt.value.func, ast.Attribute), "not_string_transform")
        call = stmt.value
        require((call.func.attr == "sub" and call.args and _named(call.args[-1], name))
                or (call.func.attr in {"replace", "strip", "lower", "upper"}
                    and _named(call.func.value, name)), "not_string_transform")
    for stmt in new[index:index+count]:
        require(_target(stmt) == name and isinstance(stmt.value, ast.Call), "write_target")
        call = stmt.value
        require(isinstance(call.func, ast.Attribute) and _named(call.func.value, name)
                and call.func.attr == "replace" and not call.keywords
                and len(call.args) == 2 and all(map(_literal, call.args))
                and call.args[0].value != call.args[1].value, "not_string_transform")


def _append(stmt):
    require(isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call), "invalid_branch")
    call = stmt.value
    require(isinstance(call.func, ast.Attribute) and call.func.attr == "append"
            and isinstance(call.func.value, ast.Name) and not call.keywords
            and len(call.args) == 1 and not isinstance(call.args[0], ast.Starred), "invalid_branch")
    return call.func.value.id, call.args[0]


def _default(prefix, old, new, args):
    require(isinstance(new, ast.If) and _same(old.test, new.test)
            and _same(old.body, new.body) and not old.orelse
            and len(old.body) == len(new.orelse) == 1, "invalid_branch")
    name, fmt = _append(old.body[0])
    target, value = _append(new.orelse[0])
    require(target == name and name not in args and isinstance(fmt, ast.JoinedStr)
            and len(fmt.values) == 3 and _literal(fmt.values[0]) and _literal(fmt.values[2])
            and isinstance(fmt.values[1], ast.FormattedValue), "invalid_branch")
    require(not any(isinstance(n, ast.NamedExpr) or _named(n, name)
                    for n in ast.walk(old.test)), "invalid_branch")
    # Walk back through contiguous local appends to a real list literal.
    for stmt in reversed(prefix):
        if _target(stmt) == name:
            require(isinstance(stmt.value, ast.List), "write_target")
            break
        receiver, arg = _append(stmt)
        require(receiver == name and not any(isinstance(n, ast.NamedExpr) or _named(n, name)
                                             for n in ast.walk(arg)), "write_target")
    else:
        raise ValueError("write_target")
    if isinstance(value, ast.JoinedStr) and len(value.values) == 1:
        value = value.values[0]
    left, right = fmt.values[0].value, fmt.values[2].value
    require(_literal(value) and value.value.startswith(left) and value.value.endswith(right)
            and len(value.value) > len(left)+len(right), "invalid_branch")


def _number(node):
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        node = node.operand
    return (isinstance(node, ast.Constant) and type(node.value) in (int, float)
            and abs(node.value) <= 2**32 and math.isfinite(node.value))


_WRAPPERS = frozenset("""
    float double int round long half transpose permute movedim reshape view
    contiguous squeeze unsqueeze swapaxes to
""".split())


def _calculation(old, new, args, prefix, function, *, in_branch=False):
    rebound = patch_v2._bindings(ast.Module(body=prefix, type_ignores=[]))
    require(type(old) is type(new) and (isinstance(old, ast.Return)
            or (_target(old) and _target(old) == _target(new))), "write_target")
    before, after = old.value, new.value
    # Peel identical outer methods while preserving all their argument expressions.
    wrappers = 0
    while True:
        require(isinstance(before, ast.Call) and isinstance(after, ast.Call), "changed_call")
        if _same(before.func, after.func):
            break
        a, b = before.func, after.func
        require(wrappers < 3 and isinstance(a, ast.Attribute) and isinstance(b, ast.Attribute)
                and a.attr == b.attr and a.attr in _WRAPPERS
                and _same(before.args, after.args) and _same(before.keywords, after.keywords),
                "changed_call")
        before, after = a.value, b.value
        wrappers += 1
    target = before.func
    if isinstance(target, ast.Attribute):
        receiver = target.value
        while isinstance(receiver, ast.Attribute) and not receiver.attr.startswith("__"):
            receiver = receiver.value
        require(isinstance(receiver, ast.Name), "changed_call")
        name = target.attr
    elif isinstance(target, ast.Name) and target.id not in args | rebound:
        name = target.id
    else:
        raise ValueError("changed_call")
    require(name != function, "changed_call")
    if (not in_branch and wrappers and name in {"where", "clamp", "clip"}
            and len(before.args) == len(after.args) == 3
            and not before.keywords and not after.keywords):
        require(_same(before.args[0], after.args[0])
                and all(map(_number, before.args[1:] + after.args[1:])), "changed_call")
        return
    require(name in patch_v4._COMPUTATIONS and before.keywords
            and _same(before.args, after.args)
            and not any(isinstance(v, ast.Starred) for v in before.args)
            and all(k.arg for k in before.keywords)
            and len(after.keywords) == len(before.keywords)+1, "changed_call")
    eligible = args - rebound
    if in_branch:
        # A branch can reuse an already supplied local variable, never introduce
        # a new read from an unrelated parameter, global or sibling branch.
        locals_here = args | {v for stmt in prefix for v in patch_v4._local_targets(stmt)}
        passed = [*before.args, *(kw.value for kw in before.keywords)]
        eligible = locals_here & {v.id for v in passed if isinstance(v, ast.Name)}
    existing = {v.arg for v in before.keywords}
    extra = [k for k in after.keywords if k.arg not in existing]
    require(len(extra) == 1 and extra[0].arg and not extra[0].arg.startswith("_")
            and extra[0].arg not in {"out", "inplace", "file", "callback", "output"}
            and isinstance(extra[0].value, ast.Name)
            and extra[0].value.id in eligible - {"self", "cls"}
            and _same(before.keywords, [k for k in after.keywords if k is not extra[0]]),
            "changed_call")


def _branch_call(old, new, args, prefix, function):
    """Only one immediate statement in one arm may change. Never descend again."""
    require(isinstance(new, ast.If) and _same(old.test, new.test), "invalid_branch")
    changes = []
    for left, right in ((old.body, new.body), (old.orelse, new.orelse)):
        require(len(left) == len(right), "invalid_branch")
        for index, (a, b) in enumerate(zip(left, right, strict=True)):
            if not _same(a, b):
                changes.append((a, b, left[:index]))
    require(len(changes) == 1, "invalid_branch")
    before, after, previous = changes[0]
    _calculation(before, after, args, prefix + previous, function, in_branch=True)


def _refine(source, cite, raw):
    text, _, _ = pair_edit._validate(source, cite)
    data = patch_v3._parse(raw)
    require(type(data) is dict and data.keys() == patch_v4.REPLY.keys()
            and all(type(x) is str for x in data.values())
            and data["action"] in ("edit", "insert"), "invalid_edit_fields")
    require(all(re.fullmatch("[1-9][0-9]{0,5}", data[k]) for k in ("start", "end")), "line_range")
    first, last = int(data["start"]), int(data["end"])
    outer, old, end, args, _ = patch_v2._scope(text, cite)
    require(cite["start"] <= first <= last <= cite["end"] <= end
            and (data["action"] == "edit" or first == last), "line_range")
    require(not any(isinstance(n, (ast.Global, ast.Nonlocal, ast.Yield, ast.YieldFrom))
                    for stmt in old for n in ast.walk(stmt)), "scope_change")
    doc = ast.get_docstring(ast.Module(body=old, type_ignores=[]), clean=False)
    offset = int(doc is not None)
    require(offset < len(old) and first >= old[offset].lineno, "body_only")
    block = patch_v3._code(data["replacement"])
    lines = text.split("\n")
    anchor = next((s for s in lines[first-1:cite["end"]] if s.strip()), "")
    require(anchor and not anchor.lstrip().startswith("#") and "\t" not in anchor, "line_range")
    margin = anchor[:len(anchor)-len(anchor.lstrip(" "))]
    stop = first-1 if data["action"] == "insert" else last
    # The sole range correction preserves the immediately following if header.
    # Require an intact first branch and an added literal else in the AST below.
    trim = any(isinstance(a, ast.If) and isinstance(b, ast.If) and first == a.lineno
               and a.end_lineno+1 == b.lineno == last and b.body[0].lineno == last+1
               for a, b in zip(old, old[1:]))
    lines[first-1:stop-int(trim)] = indent(block, margin).split("\n")
    candidate = "\n".join(lines)
    new_outer, new, *_ = patch_v2._scope(candidate, cite)
    require(outer == new_outer and not _same(old, new), "scope_change")
    i = next((j for j, (a, b) in enumerate(zip(old, new)) if not _same(a, b)), min(len(old), len(new)))
    if len(old) != len(new):
        require(not trim, "invalid_branch")
        fn = next(n for n in ast.walk(ast.parse(text)) if isinstance(n, pair_edit._FUNCTION)
                  and n.lineno == cite["function_start"])
        _map_strings(old, new, i, fn)
    else:
        require(_same(old[i+1:], new[i+1:]), "scope_change")
        if (isinstance(old[i], ast.If) and isinstance(new[i], ast.If)
                and not old[i].orelse and new[i].orelse):
            _default(old[:i], old[i], new[i], args)
        else:
            require(not trim, "invalid_branch")
            check = _branch_call if isinstance(old[i], ast.If) else _calculation
            check(old[i], new[i], args, old[:i], cite["symbol"].split(".")[-1])
    path = cite["path"]
    diff = difflib.unified_diff(text.splitlines(True), candidate.splitlines(True),
                                "a/" + path, "b/" + path)
    return candidate.encode(), "".join(diff).encode()


def render(source: bytes, cite: dict, raw: str) -> tuple[bytes, bytes]:
    try:
        return patch_v4.render(source, cite, raw)
    except ValueError as exc:
        if str(exc) not in {"protected_effect", "unknown_name", "line_range", "compile_error",
                            "changed_call", "unsafe_expression", "scope_change", "invalid_branch"}:
            raise
    try:
        return _refine(source, cite, raw)
    except (SyntaxError, OverflowError, RecursionError):
        raise ValueError("compile_error") from None
