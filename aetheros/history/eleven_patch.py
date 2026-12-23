"""Atomic single-function edits with lexical scopes for comprehensions and block review."""
import ast
from collections import Counter
import difflib
import re
from textwrap import dedent

from . import pair_edit, patch_v2, patch_v4, path_patch as old, ten_patch
from .admission import require

COMPS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
FIELDS = old.FIELDS | {"real", "imag", "start", "stop", "step", "sep", "T", "is_floating_point"}
METHODS = old.PURE | {"is_integer", "endswith", "casefold", "removeprefix", "removesuffix",
                       "rpartition", "isdecimal", "expand_as", "splitlines", "tolist", "item",
                       "squeeze", "narrow", "select", "flatten", "unsqueeze", "round", "detach",
                       "clamp_min", "clamp_max", "pad", "repeat_interleave", "index_select", "numel",
                       "softmax", "sigmoid", "contiguous", "trunc", "floor", "ceil", "transpose"}
BUILTINS = old.SAFE_CALLS | {"all", "any", "frozenset", "abs", "reversed", "ord", "chr", "divmod"}
NESTED = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


def bindings(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}


def _ordinary(nodes):
    """Do not export bindings from inner scopes."""
    for n in nodes:
        if isinstance(n, (*COMPS, *NESTED)):
            continue
        yield n
        yield from _ordinary(ast.iter_child_nodes(n))


def lexicals(body, known, fresh):
    """Evaluate iterable before target, then guards and later iterables, then result."""
    def expr(n, available):
        if isinstance(n, NESTED):
            return
        if isinstance(n, COMPS):
            local = available.copy()
            for gen in n.generators:
                expr(gen.iter, local)
                require(not bindings(gen.target) & BUILTINS, "shadowed_name")
                require(not gen.is_async and all(isinstance(x, (ast.Name, ast.Starred, ast.Tuple,
                        ast.List, ast.Store)) for x in ast.walk(gen.target)), "unsafe_comprehension_target")
                local |= bindings(gen.target)
                for test in gen.ifs:
                    expr(test, local)
            for result in (n.key, n.value) if isinstance(n, ast.DictComp) else (n.elt,):
                expr(result, local)
            return
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
            require(n.id in available, "unbound_local" if n.id in fresh else "unknown_name")
        for child in ast.iter_child_nodes(n):
            expr(child, available)

    def block(stmts, env):
        for stmt in stmts:
            if isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                if stmt.value:
                    expr(stmt.value, env)
                targets = stmt.targets if isinstance(stmt, ast.Assign) else (stmt.target,)
                for target in targets:
                    if isinstance(stmt, ast.AugAssign):
                        require(not bindings(target) - env, "unbound_local")
                    expr(target, env)
                    if stmt.value:
                        env |= bindings(target)
            elif isinstance(stmt, ast.If):
                expr(stmt.test, env)
                a = block(stmt.body, env.copy())
                b = block(stmt.orelse, env.copy())
                stop = (ast.Return, ast.Raise, ast.Continue, ast.Break)
                if isinstance(stmt.body[-1], stop):
                    env |= b
                elif stmt.orelse and isinstance(stmt.orelse[-1], stop):
                    env |= a
                else:
                    env |= a & b
            elif isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
                more = set()
                if isinstance(stmt, ast.While):
                    expr(stmt.test, env)
                else:
                    expr(stmt.iter, env)
                    more = bindings(stmt.target)
                block(stmt.body, env | more)
                block(stmt.orelse, env.copy())
            elif isinstance(stmt, (ast.Try, ast.TryStar)):
                success = block(stmt.body, env.copy())
                exits = [block(stmt.orelse, success)]
                for handler in stmt.handlers:
                    if handler.type:
                        expr(handler.type, env)
                    exits.append(block(handler.body, env | ({handler.name} if handler.name else set())))
                env |= set.intersection(*exits)
                env = block(stmt.finalbody, env)
            else:
                expr(stmt, env)
        return env

    block(body, known.copy())


def guard(before, after, args, tree):
    a, _, _, calls, fixed, writes = ten_patch._facts(before)
    b, _, _, invoked, immutable, updates = ten_patch._facts(after)
    require(fixed == immutable and writes == updates and old._sensitive(a) == old._sensitive(b), "protected_effect")
    def effects(nodes):
        return Counter(ast.dump(n.value) for n in nodes if isinstance(n, ast.Expr)
                       and isinstance(n.value, ast.Call))

    require(effects(a) == effects(b), "protected_effect")
    require(not patch_v4._same(before, after), "unchanged")
    require(len(b) <= 3*len(a)+50, "excessive_change")
    allowed = BUILTINS - patch_v2._bindings(tree)
    imports = {n.asname or n.name.split(".")[0] for stmt in tree.body
               if isinstance(stmt, (ast.Import, ast.ImportFrom)) for n in stmt.names}
    visible = set(args) | (imports & {"math", "re", "json", "np", "torch"})
    visible |= {n.id for n in _ordinary(before) if isinstance(n, ast.Name)}
    visible |= {n.name for n in a if isinstance(n, (*NESTED, ast.ExceptHandler)) and getattr(n, "name", None)}
    stores = {n.id for n in _ordinary(before) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    changed = {n.id for n in _ordinary(after) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)} - stores
    require(not changed & (visible | BUILTINS), "shadowed_name")
    # Original comprehensions may reference free names, but never export their iteration variables.
    for n in a:
        if isinstance(n, COMPS):
            visible |= {x.id for x in ast.walk(n) if isinstance(x, ast.Name)} - bindings(n)
    lexicals(after, (visible-stores) | args | allowed, changed | stores)
    attrs = {n.attr for n in a if isinstance(n, ast.Attribute)}
    for node in b:
        if isinstance(node, ast.Attribute):
            require(node.attr in attrs or node.attr in FIELDS or node.attr in METHODS, "unknown_attribute")
        if isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Name) and fn.id in allowed:
                continue
            if isinstance(fn, ast.Attribute) and fn.attr in METHODS:
                continue
            require(invoked[ast.dump(fn)] <= calls[ast.dump(fn)], "new_call")

    def loops(nodes):
        return Counter(ast.dump(n.test if isinstance(n, ast.While) else n.iter)
                       for n in nodes if isinstance(n, (ast.While, ast.For, ast.AsyncFor, ast.comprehension)))

    for expr, count in (loops(b)-loops(a)).items():
        # A new comprehension may consume an existing collection. No computed generators or nested loops.
        valid = [n for n in b if isinstance(n, COMPS) and len(n.generators) == 1
                 and isinstance(n.generators[0].iter, ast.Name) and ast.dump(n.generators[0].iter) == expr]
        require(count == 1 and len(valid) == 1 and all(
            not isinstance(n, (ast.While, ast.For, ast.AsyncFor))
            or ast.dump(n.test if isinstance(n, ast.While) else n.iter) != expr for n in b), "new_iteration")
    require(sum(isinstance(n, ast.comprehension) for n in b)
            <= 1+sum(isinstance(n, ast.comprehension) for n in a), "new_iteration")


def repair_indent(code, margin):
    """Accept source with a complete margin or a stripped first line."""
    lines = code.strip("\n").split("\n")
    if len(lines) > 1 and lines[0].strip() and not lines[0].startswith(" "):
        needed = 4 if lines[0].rstrip().endswith(":") else 0
        pad = min((len(x)-len(x.lstrip()) for x in lines[1:] if x.strip()), default=0)
        child = next((s for s in lines[1:] if s.strip()), "")
        if margin and pad >= margin and len(child)-len(child.lstrip()) >= margin+needed:
            lines[1:] = [x[margin:] for x in lines[1:]]
    return dedent("\n".join(lines)).strip("\n")


def render(source, cite, edits):
    """Use one-based function-relative positions, never apply a fuzzy global replacement."""
    try:
        text, _, _ = pair_edit._validate(source, cite)
        _, labels = ten_patch.context(source, cite)
        lines = text.split("\n")
        changes = []
        require(isinstance(edits, list) and 1 <= len(edits) <= 4, "change_count")
        for item in edits:
            require(isinstance(item, dict) and item.keys() == {"at", "new"}
                    and all(isinstance(x, str) for x in item.values())
                    and re.fullmatch(r"[1-9]\d{0,4}(-[1-9]\d{0,4})?", item["at"]), "line_range")
            a, *rest = [int(i)+cite["start"]-1 for i in item["at"].split("-")]
            end = rest[0] if rest else a
            require(str(a) in labels and str(end) in labels and a <= end, "line_range")
            base = lines[a-1]
            code = repair_indent(item["new"], len(base)-len(base.lstrip()))
            changes.append(dict(at=str(a), end=str(end), new=code))
        candidate = ten_patch._splice(text, cite, changes, labels)
        check(text, candidate, cite)
        path = cite["path"]
        diff = "".join(difflib.unified_diff(text.splitlines(True), candidate.splitlines(True),
                                             "a/" + path, "b/" + path))
        require(len(diff.encode()) <= 16384, "diff_limit")
        return candidate.encode(), diff.encode(), changes
    except (SyntaxError, OverflowError, RecursionError, UnicodeError):
        raise ValueError("compile_error") from None


def check(text, candidate, cite):
    outer, before, _, args, _ = patch_v2._scope(text, cite)
    other, after, *_ = patch_v2._scope(candidate, cite)
    require(outer == other and ast.get_docstring(ast.Module(body=before, type_ignores=[]), clean=False)
            == ast.get_docstring(ast.Module(body=after, type_ignores=[]), clean=False), "outside_function")
    guard(before, after, args, ast.parse(text))
