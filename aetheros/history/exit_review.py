"""Development diagnostic for an early return in a single existing Python function.

Only for the separate isolated review of rejected first answers. Reconstruct the
model's exact replacement before checking its shape. Never synthesize a fix.
"""

import ast
import difflib
from textwrap import indent

from . import pair_edit, patch_v2, patch_v3
from .admission import require


def _candidate(text, snippet, offset, cite, raw, arm):
    if arm == "A":
        before, after = patch_v2._fields(raw)
        pos, size, block = patch_v2._anchor(snippet, before, after)
        lo = offset + pos
        return text[:lo] + block + text[lo+size:]
    data = patch_v3._parse(raw)
    require(arm == "B" and data["action"] in {"insert", "edit"}, "not a range edit")
    first, last = int(data["start"]), int(data["end"])
    require(cite["start"] <= first <= last <= cite["end"] and str(first) == data["start"]
            and str(last) == data["end"] and (first == last or data["action"] == "edit"), "line range")
    lines = text.split("\n")
    anchor = lines[first-1]
    require(anchor.strip() and not anchor.lstrip().startswith("#") and "\t" not in anchor, "bad anchor")
    margin = anchor[:len(anchor) - len(anchor.lstrip(" "))]
    end = first-1 if data["action"] == "insert" else last
    lines[first-1:end] = indent(patch_v3._code(data["replacement"]), margin).split("\n")
    return "\n".join(lines)


def _bare(stmt):
    return isinstance(stmt, ast.Return) and (stmt.value is None or
           (isinstance(stmt.value, ast.Constant) and stmt.value.value is None))


def _known(stmts, args):
    known = set(args)
    for stmt in stmts:
        if isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                known.update(n.id for n in ast.walk(target)
                             if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
    return known


def _check(old, new, args):
    require(not any(isinstance(n, (ast.Nonlocal, ast.Global, ast.Yield, ast.YieldFrom))
                    for stmt in old for n in ast.walk(stmt)), "not a local function")
    a, b = [list(map(ast.dump, seq)) for seq in (old, new)]
    i = next((j for j in range(min(len(a), len(b))) if a[j] != b[j]), None)
    require(i is not None and type(new[i]) is ast.If, "expected a single conditional exit")
    guard = new[i]
    require(len(guard.body) == 1 and not guard.orelse and isinstance(guard.body[0], ast.Return),
            "not an early return")
    result = guard.body[0]
    if len(a) == len(b):
        # A guard that used to raise may return None. Protect the condition and all siblings.
        original = old[i]
        require(a[i+1:] == b[i+1:] and isinstance(original, ast.If) and not original.orelse
                and len(original.body) == 1 and isinstance(original.body[0], ast.Raise)
                and ast.dump(original.test) == ast.dump(guard.test) and _bare(result)
                and all(_bare(n) for stmt in old for n in ast.walk(stmt) if isinstance(n, ast.Return)),
                "not a bare exit at an existing exception guard")
        return "bare_exit"
    # A new, simple condition may short circuit to the existing final return.
    require(a[i:] == b[i+1:] and isinstance(old[-1], ast.Return) and a[-1] == ast.dump(result),
            "not the original return")
    known = _known(old[:i], args)
    test = guard.test
    require(isinstance(test, ast.Compare) and isinstance(test.left, ast.Name)
            and test.left.id in known and len(test.ops) == 1
            and isinstance(test.ops[0], (ast.Eq, ast.Lt, ast.LtE, ast.Is))
            and isinstance(test.comparators[0], ast.Constant)
            and type(test.comparators[0].value) in (int, bool, type(None)),
            "expected local comparison with a literal")
    for node in ast.walk(result):
        require(type(node) in (ast.Return, ast.Tuple, ast.Dict, ast.List, ast.Load, ast.Constant, ast.Name)
                and (not isinstance(node, ast.Name) or node.id in known)
                and (not isinstance(node, ast.Dict) or all(isinstance(k, ast.Constant) for k in node.keys)),
                "not a local return")
    return "existing_return"


def review(task, cite, arm, raw):
    require(cite["path"] == task.target and cite["revision"] == task.revision, "outside scope")
    source = task.files[task.target]
    # This additional review is strictly limited to the original refusal category.
    try:
        (patch_v2 if arm == "A" else patch_v3).render(source, cite, raw)
    except ValueError as exc:
        require(str(exc) == "protected_effect", "ineligible refusal")
    else:
        raise ValueError("not rejected")
    text, snippet, offset = pair_edit._validate(source, cite)
    candidate = _candidate(text, snippet, offset, cite, raw, arm)
    before, old, end, args, _ = patch_v2._scope(text, cite)
    after, new, *_ = patch_v2._scope(candidate, cite)
    require(before == after and end >= cite["end"], "outer scope changed")
    rule = _check(old, new, args)
    diff = difflib.unified_diff(text.splitlines(True), candidate.splitlines(True),
                                "a/" + task.target, "b/" + task.target)
    return rule, candidate.encode(), "".join(diff).encode()
