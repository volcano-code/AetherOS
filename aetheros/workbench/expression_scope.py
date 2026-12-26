"""Static visibility at an expression. Do not import the target or evaluate defaults."""

import ast
from collections import Counter
from dataclasses import dataclass
from inspect import Parameter as Param, Signature
import re

from aetheros.history import eleven_patch as policy, path_patch
from aetheros.history.admission import require
from aetheros.history.snapshot import digest
from . import call_search

BUILTINS = policy.BUILTINS - {"map", "filter", "type", "iter", "next", "pow"}
METHODS = policy.METHODS - {"format_map", "resize"}
IMMUTABLE = path_patch.SENSITIVE | {
    "append",
    "extend",
    "insert",
    "discard",
    "pop",
    "clear",
    "update",
    "setdefault",
    "sort",
    "reverse",
    "flush",
    "send",
    "save",
    "close",
    "write_text",
    "write_bytes",
    "read_text",
    "read_bytes",
    "rename",
    "touch",
    "chmod",
    "truncate",
    "add_",
}
NESTED = policy.NESTED
COMPS = policy.COMPS


def names(target):
    return {
        n.id for n in ast.walk(target) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
    }


def ordinary(body):
    """Yields nodes in this namespace. A comprehension doesn't bind its target here."""
    for n in body:
        yield n
        if not isinstance(n, NESTED + COMPS):
            yield from ordinary(ast.iter_child_nodes(n))


def bindings(body):
    for n in ordinary(body):
        if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load):
            yield n.id
        elif isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            yield n.name
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for entry in n.names:
                yield entry.asname or entry.name.split(".")[0]
        elif isinstance(n, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and n.name:
            yield n.name


def params(fn):
    a = fn.args
    return {p.arg for p in [*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg] if p}


def signature(fn):
    """Only statically declared parameters. No inference from a permissive **kwargs stub."""
    a = fn.args
    result = []
    for i, p in enumerate([*a.posonlyargs, *a.args]):
        kind = Param.POSITIONAL_ONLY if i < len(a.posonlyargs) else Param.POSITIONAL_OR_KEYWORD
        default = None if i >= len(a.posonlyargs) + len(a.args) - len(a.defaults) else Param.empty
        result.append(Param(p.arg, kind, default=default))
    if a.vararg:
        result.append(Param(a.vararg.arg, Param.VAR_POSITIONAL))
    for p, d in zip(a.kwonlyargs, a.kw_defaults, strict=True):
        result.append(Param(p.arg, Param.KEYWORD_ONLY, default=None if d else Param.empty))
    return Signature(result)


def accepted(sig, call):
    keys = [kw.arg for kw in call.keywords]
    require(
        None not in keys and not any(isinstance(a, ast.Starred) for a in call.args),
        "signature_mismatch",
    )
    require(len(set(keys)) == len(keys), "duplicate_keyword")
    try:
        sig.bind(*call.args, **dict.fromkeys(keys))
    except TypeError as exc:
        raise ValueError("signature_mismatch") from exc


def has_write(fn):
    for node in ast.walk(fn):
        if isinstance(
            node, (ast.Global, ast.Nonlocal, ast.Delete, ast.With, ast.AsyncWith, ast.Yield)
        ):
            return True
        if isinstance(node, (ast.Attribute, ast.Subscript)) and isinstance(node.ctx, ast.Store):
            return True
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            if name in IMMUTABLE or name.startswith("__"):
                return True
    return False


def dependency(repo, qual):
    mod, _, cls = qual.rpartition(".")
    paths = [
        p
        for p in repo.files
        if call_search.module(p).removeprefix("src.") == mod.removeprefix("src.")
    ]
    if len(paths) != 1 or any(
        part in {"test", "tests", "fixtures"} for part in paths[0].split("/")
    ):
        return None
    try:
        root = ast.parse(repo.files[paths[0]].decode())
    except (UnicodeError, SyntaxError, ValueError, RecursionError):
        return None
    if list(bindings(root.body)).count(cls) != 1:
        return None
    return root, paths[0], cls


def records(repo, tree, path, used, counts, deps):
    """Admit individual declared fields of non-inherited frozen dataclasses only."""
    imports = call_search.aliases(tree, path)
    result = {}
    for name in sorted(used):
        if counts[name] != 1 or not name[:1].isupper():
            continue
        found = dependency(repo, imports[name]) if name in imports else (tree, path, name)
        if not found:
            continue
        root, target, cls = found
        for node in root.body:
            if not (
                isinstance(node, ast.ClassDef)
                and node.name == cls
                and not node.bases
                and not node.keywords
                and len(node.decorator_list) == 1
            ):
                continue
            decorator = node.decorator_list[0]
            if not (
                isinstance(decorator, ast.Call)
                and isinstance(decorator.func, ast.Name)
                and call_search.aliases(root, target).get(decorator.func.id)
                == "dataclasses.dataclass"
                and list(bindings(root.body)).count(decorator.func.id) == 1
                and not decorator.args
                and all(
                    k.arg in {"slots", "frozen", "kw_only", "order"} for k in decorator.keywords
                )
                and any(
                    k.arg == "frozen"
                    and isinstance(k.value, ast.Constant)
                    and k.value.value is True
                    for k in decorator.keywords
                )
            ):
                continue
            if {"__init__", "__post_init__", "__new__"} & set(bindings(node.body)):
                continue
            result[name] = {
                s.target.id
                for s in node.body
                if isinstance(s, ast.AnnAssign)
                and isinstance(s.target, ast.Name)
                and not s.target.id.startswith("_")
            }
            if target != path:
                deps[target] = digest(repo.files[target])
    return result


def vocabulary(repo, tree, path, used, counts):
    """Public constructor fields and paired punctuation-delimited literals from direct dependencies."""
    imports = call_search.aliases(tree, path)
    fields = set()
    literals = set()
    dependencies = {}
    for n in tree.body:
        if not (
            isinstance(n, ast.Assign)
            and len(n.targets) == 1
            and isinstance(n.targets[0], ast.Name)
            and isinstance(n.value, ast.Call)
            and isinstance(n.value.func, ast.Name)
        ):
            continue
        obj = n.targets[0].id
        init = n.value.func.id
        if obj not in used or counts[obj] != 1 or counts[init] != 1 or init not in imports:
            continue
        found = dependency(repo, imports[init])
        if not found:
            continue
        root, target, cls = found
        constructors = [
            f
            for c in root.body
            if isinstance(c, ast.ClassDef) and c.name == cls
            for f in c.body
            if isinstance(f, ast.FunctionDef) and f.name == "__init__"
        ]
        if len(constructors) != 1:
            continue
        dependencies[target] = digest(repo.files[target])
        for inner in ordinary(constructors[0].body):
            if (
                isinstance(inner, ast.Attribute)
                and isinstance(inner.ctx, ast.Store)
                and isinstance(inner.value, ast.Name)
                and inner.value.id == "self"
                and not inner.attr.startswith("_")
            ):
                fields.add(obj + "." + inner.attr)
            if (
                isinstance(inner, ast.Constant)
                and type(inner.value) is str
                and re.fullmatch(r"[<\[{|]{1,3}[A-Za-z][\w-]{1,36}[>\]}|]{1,3}", inner.value)
            ):
                literals.add(inner.value)
    return sorted(fields), sorted(literals)[:10], dependencies


@dataclass(frozen=True)
class Frame:
    name: str
    nested: bool
    known: set
    local: set
    builtins: set
    signatures: dict
    attrs: set
    fields: list
    keys: dict
    constants: dict
    dependencies: dict
    records: dict


def frame(repo, tree, path, fn, scope, outer=None):
    args = params(fn)
    local = set(bindings(fn.body)) | args
    counts = Counter(bindings(tree.body))
    used = {
        n.id for n in ordinary(fn.body) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
    }
    # Free references inside a comprehension can be reused, not its loop variables.
    for n in ordinary(fn.body):
        if isinstance(n, COMPS):
            used |= {x.id for x in ast.walk(n) if isinstance(x, ast.Name)} - names(n)
    used -= local
    allowed = BUILTINS - local - counts.keys()
    imports = call_search.aliases(tree, path)
    libs = {
        k for k, v in imports.items() if k == v and k in {"math", "re", "json"} and counts[k] == 1
    }
    constants = {}
    signatures = {}
    for n in tree.body:
        if (
            isinstance(n, ast.FunctionDef)
            and not n.decorator_list
            and counts[n.name] == 1
            and n.name in used
            and not has_write(n)
        ):
            signatures[n.name] = signature(n)
        if (
            isinstance(n, ast.Assign)
            and len(n.targets) == 1
            and isinstance(n.targets[0], ast.Name)
            and isinstance(n.value, ast.Constant)
            and type(n.value.value) in (int, float, str)
        ):
            key = n.targets[0].id
            if (
                key.isupper()
                and counts[key] == 1
                and key not in local
                and re.search(r"_(LEN|SIZE|LIMIT|MAX|LENGTH|MIN|TRUNC_MARK)$", key)
                and not re.search("PASSWORD|SECRET|API_KEY|TOKEN|CREDENTIAL", key)
                and (
                    type(n.value.value) in (int, float)
                    and abs(n.value.value) <= 10**7
                    or key.endswith("_TRUNC_MARK")
                    and len(str(n.value.value)) <= 32
                )
            ):
                constants[key] = n.value.value
    visible = used | (libs - local) | args | constants.keys()
    if outer:
        # Captures must already have been used by this method and must be stable parameters.
        captures = used & (params(outer) | set(bindings(outer.body)))
        require(captures <= params(outer) - set(bindings(outer.body)), "nested_scope")
        allowed -= params(outer) | set(bindings(outer.body))
        visible -= (params(outer) | set(bindings(outer.body))) - captures - args
        for name in captures:
            signatures.pop(name, None)
        constants = {k: v for k, v in constants.items() if k not in params(outer)}
    attrs = {n.attr for n in ast.walk(fn) if isinstance(n, ast.Attribute)}
    fields, literals, deps = vocabulary(repo, tree, path, used, counts)
    keys = {f"K{i}": v for i, v in enumerate(literals) if f"K{i}" not in visible | local}
    declared = records(repo, tree, path, used, counts, deps)
    return Frame(
        scope,
        bool(outer),
        visible,
        local,
        allowed,
        signatures,
        attrs,
        fields,
        keys,
        constants,
        deps,
        declared,
    )


def pure(call, ctx):
    fn = call.func
    if isinstance(fn, ast.Name):
        return fn.id in ctx.builtins
    if isinstance(fn, ast.Attribute):
        if isinstance(fn.value, ast.Name) and fn.value.id == "dict" and fn.attr == "fromkeys":
            return "dict" in ctx.builtins
        return fn.attr in METHODS
    return False


def safe_branch(stmt, ctx):
    for n in ast.walk(stmt):
        if isinstance(
            n,
            (
                ast.Expr,
                ast.Delete,
                ast.With,
                ast.Raise,
                ast.Assert,
                ast.Try,
                ast.NamedExpr,
                *NESTED,
            ),
        ):
            return False
        if isinstance(n, (ast.Attribute, ast.Subscript)) and not isinstance(n.ctx, ast.Load):
            return False
        if isinstance(n, ast.Call) and not pure(n, ctx):
            return False
    return True


def validate(ctx, env, old, new):
    """Compare the selected expression only. Unchanged surroundings are checked by AST projection."""

    def effects(node):
        # Preserve multiplicity, execution order and conditional evaluation of opaque calls.
        frozen = []

        def visit(n, control):
            for child in ast.iter_child_nodes(n):
                branch = control
                if isinstance(n, (ast.BoolOp, ast.IfExp, ast.Compare, *COMPS)):
                    branch = (*control, ast.dump(n))
                visit(child, branch)
            if isinstance(n, ast.Call) and not pure(n, ctx):
                frozen.append((ast.dump(n), control))

        visit(node, ())
        return frozen

    for n in ast.walk(new):
        if isinstance(
            n,
            (
                ast.NamedExpr,
                ast.Lambda,
                ast.Yield,
                ast.YieldFrom,
                ast.Await,
                ast.Starred,
                ast.JoinedStr,
            ),
        ):
            raise ValueError("protected_effect")
        if isinstance(n, ast.Name):
            require(not n.id.startswith("__") and n.id not in IMMUTABLE, "protected_effect")
        if isinstance(n, ast.Attribute):
            require(not n.attr.startswith("__") and n.attr not in IMMUTABLE, "protected_effect")
        if isinstance(n, ast.Call):
            require(
                all(kw.arg and not kw.arg.startswith("__") for kw in n.keywords), "protected_effect"
            )
        if (
            isinstance(n, ast.Dict)
            and n.keys
            or isinstance(n, (ast.List, ast.Set))
            and len(n.elts) > 3
        ):
            raise ValueError("unsafe_lookup")
    before, after = effects(old), effects(new)
    if before != after:
        raise ValueError("protected_effect" if before else "new_call")
    require(not any(isinstance(n, COMPS) for n in ast.walk(new)), "protected_effect")
    for n in ast.walk(new):
        if isinstance(n, ast.Name) and n.id not in env | ctx.builtins:
            raise ValueError("unbound_local" if n.id in ctx.local else "unknown_name")
        if isinstance(n, ast.Attribute):
            require(
                n.attr in ctx.attrs | policy.FIELDS | {"fromkeys"} or ast.unparse(n) in ctx.fields,
                "unknown_attribute",
            )
