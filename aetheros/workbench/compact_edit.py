"""Lossless expression unwrapping and conservative method checks for the separate short prompt."""

import ast
from collections import Counter
import re

from aetheros.history.admission import require
from . import call_search, expression_edit as base, expression_scope as scope


def expression(slot, raw):
    """Remove exactly one redundant, matching wrapper. Never extract a fragment from a block."""
    require(len(raw.encode()) <= 1536 and all(ord(c) >= 32 for c in raw), "compile_error")
    text = raw.strip()
    try:
        ast.parse(text, mode="eval")
        return text
    except SyntaxError:
        pass
    require("#" not in text and ";" not in text and "\\" not in text, "compile_error")
    try:
        if slot.role == "condition" and text.endswith(":"):
            text = re.sub(r"^elif\b", "if", text)
            root = ast.parse(text + " pass")
            require(
                len(root.body) == 1
                and isinstance(root.body[0], ast.If)
                and len(root.body[0].body) == 1
                and isinstance(root.body[0].body[0], ast.Pass)
                and not root.body[0].orelse,
                "compile_error",
            )
            return ast.unparse(root.body[0].test)
        if slot.role == "keywords":
            return text
        module = ast.parse(text)
        require(len(module.body) == 1, "compile_error")
        stmt = module.body[0]
        if slot.role == "return" and isinstance(stmt, ast.Return) and stmt.value is not None:
            return ast.unparse(stmt.value)
        if (
            slot.role in {"value", "keyword"}
            and isinstance(stmt, ast.Assign)
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
            and stmt.targets[0].id == slot.note.split(".")[-1]
        ):
            return ast.unparse(stmt.value)
    except (SyntaxError, OverflowError, RecursionError) as exc:
        raise ValueError("compile_error") from exc
    raise ValueError("compile_error")


def methods(repo, slot):
    """Only a direct constructor from a bound source file can authorize new method parameters."""
    if not slot.ctx.dependencies:
        return {}
    path = slot.proof["path"]
    tree = ast.parse(repo.files[path].decode())
    imports = call_search.aliases(tree, path)
    counts = Counter(scope.bindings(tree.body))
    found = {}
    for n in tree.body:
        if not (
            isinstance(n, ast.Assign)
            and len(n.targets) == 1
            and isinstance(n.targets[0], ast.Name)
            and isinstance(n.value, ast.Call)
            and isinstance(n.value.func, ast.Name)
        ):
            continue
        name = n.targets[0].id
        factory = n.value.func.id
        if (
            name not in slot.available
            or name in slot.ctx.local
            or counts[name] != 1
            or factory not in imports
            or counts[factory] != 1
        ):
            continue
        target = scope.dependency(repo, imports[factory])
        if not target or target[1] not in slot.ctx.dependencies:
            continue
        top, _, cls = target
        if Counter(scope.bindings(top.body))[cls] != 1:
            continue
        for c in top.body:
            if not (
                isinstance(c, ast.ClassDef)
                and c.name == cls
                and not c.decorator_list
                and not c.keywords
                and all(isinstance(b, ast.Name) and b.id == "object" for b in c.bases)
            ):
                continue
            writes = Counter(scope.bindings(c.body))
            if {"__new__", "__getattribute__", "__getattr__"} & writes.keys():
                continue
            changed = {
                x.attr
                for x in ast.walk(c)
                if isinstance(x, ast.Attribute) and not isinstance(x.ctx, ast.Load)
            }
            changed |= {
                x.attr
                for module, names in ((tree, {name, factory}), (top, {cls}))
                for x in ast.walk(module)
                if isinstance(x, ast.Attribute)
                and isinstance(x.value, ast.Name)
                and x.value.id in names
                and not isinstance(x.ctx, ast.Load)
            }
            for fn in c.body:
                if (
                    not isinstance(fn, ast.FunctionDef)
                    or fn.decorator_list
                    or fn.name.startswith("_")
                    or writes[fn.name] != 1
                    or fn.name in changed
                    or not (fn.args.args or fn.args.posonlyargs)
                ):
                    continue
                sig = scope.signature(fn)
                found[name + "." + fn.name] = sig.replace(
                    parameters=list(sig.parameters.values())[1:]
                )
    return found


def calls(node):
    return (x for x in ast.walk(node) if isinstance(x, ast.Call))


def validate(repo, table, plan):
    for record in plan:
        s = table[record["at"]]
        _, tree = base.replacement(s, record["new"])
        known = methods(repo, s)
        allowed = {(ast.unparse(c.func), k.arg) for c in calls(s.node) for k in c.keywords}
        for call in calls(tree):
            name = ast.unparse(call.func)
            if name in known:
                scope.accepted(known[name], call)
            elif call is tree and s.role == "keywords":
                scope.accepted(s.sig, call)
            else:
                require(all((name, k.arg) in allowed for k in call.keywords), "signature_mismatch")


def apply(repo, sites, plan):
    result = base.apply(repo, sites, plan)
    validate(repo, base.catalog(repo, sites), plan)
    return result
