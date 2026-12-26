"""Host-owned, parent-bound Python expression slots. No code from the proposal is executed."""

import ast
from dataclasses import dataclass
from difflib import unified_diff
import io
from textwrap import dedent
import tokenize

from aetheros.history import ten_patch
from aetheros.history.admission import require
from aetheros.history.snapshot import digest
from aetheros.ledger import canonical_json
from . import coedit, expression_scope as scope


def position(n):
    return (n.lineno, n.col_offset, n.end_lineno, n.end_col_offset)


def offsets(data):
    points = [0]
    for line in data.split(b"\n"):
        points.append(points[-1] + len(line) + 1)
    return points


@dataclass(frozen=True)
class Slot:
    role: str
    raw: str
    line: int
    proof: dict
    note: str
    available: set
    ctx: scope.Frame
    node: ast.expr
    start: int
    end: int
    sig: object = None


def catalog(repo, sites):
    require(1 <= len(sites) <= 2 and set(sites) <= {"A", "B"}, "unknown site")
    out = {}
    for label in sorted(sites):
        cite = sites[label]
        coedit.source(repo, cite)
        path = cite["path"]
        data = repo.files[path]
        tree = ast.parse(data.decode())
        fn = ten_patch._function(data.decode(), cite)
        require(fn.lineno == cite["start"] and fn.end_lineno == cite["end"], "stale citation")
        frame = scope.frame(repo, tree, path, fn, cite["symbol"])
        points = offsets(data)
        file_hash = digest(data)
        keys = []

        def slot(node, role, note, env, ctx, sig=None):
            if not isinstance(node, ast.expr) or isinstance(node, (ast.Slice, ast.Starred)):
                return
            if any(
                isinstance(
                    n,
                    (ast.NamedExpr, ast.Lambda, ast.Yield, ast.Await, ast.YieldFrom, *scope.COMPS),
                )
                or isinstance(n, ast.Dict)
                and n.keys
                for n in ast.walk(node)
            ):
                return
            first, col, last, stop = position(node)
            start, end = points[first - 1] + col, points[last - 1] + stop
            raw = data[start:end].decode()
            if "#" in raw or len(raw.encode()) > 1000:
                return
            proof = dict(
                path=path,
                revision=repo.revision,
                file=file_hash,
                scope=ctx.name,
                role=role,
                kind=type(node).__name__,
                position=list(position(node)),
                original=digest(raw.encode()),
                dependencies=ctx.dependencies,
            )
            keys.append(
                Slot(
                    role,
                    raw,
                    first - fn.lineno + 1,
                    proof,
                    note,
                    env.copy(),
                    ctx,
                    node,
                    start,
                    end,
                    sig,
                )
            )

        def scan(n, env, ctx, note=""):
            if isinstance(
                n,
                (*scope.NESTED, ast.JoinedStr, ast.NamedExpr, ast.Await, ast.Yield, ast.YieldFrom),
            ):
                return
            if isinstance(n, scope.COMPS):
                local = env.copy()
                for g in n.generators:
                    if g.is_async or not isinstance(g.target, (ast.Name, ast.Tuple)):
                        return
                    local |= scope.names(g.target)
                if hasattr(n, "elt"):
                    slot(n.elt, "element", note + " item", local, ctx)
                    scan(n.elt, local, ctx, note)
                return
            if isinstance(n, ast.Dict):
                literals = [
                    k.value for k in n.keys if isinstance(k, ast.Constant) and type(k.value) is str
                ]
                if len(set(literals)) != len(n.keys):
                    return
                for key, v in zip(literals, n.values, strict=True):
                    slot(v, "dict_value", key, env, ctx)
                    scan(v, env, ctx, key)
                return
            if isinstance(n, ast.Call):
                callee = ast.unparse(n.func)
                sig = ctx.signatures.get(callee)
                if sig is None and not scope.pure(n, ctx):
                    # Walk arguments to find inner pure lookups, never expose effectful calls.
                    if callee not in ctx.records:
                        return
                    for kw in n.keywords:
                        if kw.arg in ctx.records[callee]:
                            slot(kw.value, "keyword", callee + "." + kw.arg, env, ctx)
                            scan(kw.value, env, ctx, kw.arg)
                    return
                if (
                    sig
                    and not any(isinstance(a, ast.Starred) for a in n.args)
                    and all(k.arg for k in n.keywords)
                ):
                    slot(n, "keywords", callee + str(sig), env, ctx, sig)
                for i, arg in enumerate(n.args):
                    hint = note + " " + callee + " arg" + str(i + 1)
                    if i and isinstance(n.args[0], ast.Constant):
                        hint += " for " + repr(n.args[0].value)[:70]
                    slot(arg, "argument", hint, env, ctx)
                    scan(arg, env, ctx, note)
                for kw in n.keywords:
                    if kw.arg:
                        slot(kw.value, "keyword", callee + "." + kw.arg, env, ctx)
                        scan(kw.value, env, ctx, kw.arg)
                return
            if isinstance(n, ast.Subscript) and not isinstance(n.slice, ast.Slice):
                slot(n.slice, "index", ast.unparse(n.value), env, ctx)
            for child in ast.iter_child_nodes(n):
                scan(child, env, ctx, note)

        def block(body, known, ctx):
            env = known.copy()
            for n in body:
                if isinstance(n, ast.Return) and n.value:
                    slot(n.value, "return", "return", env, ctx)
                    scan(n.value, env, ctx)
                elif isinstance(n, (ast.Assign, ast.AnnAssign)):
                    targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                    if all(isinstance(t, ast.Name) for t in targets) and n.value:
                        target = targets[0].id
                        slot(n.value, "value", target, env, ctx)
                        scan(n.value, env, ctx, target)
                        env |= {t.id for t in targets}
                elif isinstance(n, ast.If):
                    if scope.safe_branch(n, ctx):
                        slot(n.test, "condition", "if", env, ctx)
                        scan(n.test, env, ctx)
                    env = block(n.body, env, ctx) & block(n.orelse, env, ctx)
                elif isinstance(n, ast.For):
                    if isinstance(n.iter, ast.Name) and all(
                        isinstance(a, ast.AugAssign) and isinstance(a.target, ast.Name)
                        for a in n.body
                    ):
                        slot(n.iter, "iterable", "for " + ast.unparse(n.target) + " in", env, ctx)
                    block(n.body, env | scope.names(n.target), ctx)
                    block(n.orelse, env, ctx)
                elif isinstance(n, ast.With):
                    if all(
                        isinstance(s, ast.Assign)
                        and all(isinstance(t, ast.Name) for t in s.targets)
                        for s in n.body
                    ):
                        env |= {t.id for s in n.body for t in s.targets}
                elif isinstance(n, ast.Try):
                    success = block(n.body, env, ctx)
                    paths = [block(n.orelse, success, ctx)]
                    for handler in n.handlers:
                        bound = {handler.name} if handler.name else set()
                        paths.append(block(handler.body, env | bound, ctx) - bound)
                    env = block(n.finalbody, set.intersection(*paths), ctx)
                elif (
                    isinstance(n, ast.ClassDef)
                    and not ctx.nested
                    and n in fn.body
                    and not n.decorator_list
                    and not n.keywords
                    and list(scope.bindings(fn.body)).count(n.name) == 1
                    and all(isinstance(base, (ast.Name, ast.Attribute)) for base in n.bases)
                ):
                    for m in n.body:
                        if not (
                            isinstance(m, ast.FunctionDef)
                            and not m.decorator_list
                            and list(scope.bindings(n.body)).count(m.name) == 1
                        ):
                            continue
                        qual = ctx.name + ".<locals>." + n.name + "." + m.name
                        try:
                            inner = scope.frame(repo, tree, path, m, qual, fn)
                        except ValueError:
                            continue
                        walk(m, inner)
                    env.add(n.name)
                elif isinstance(n, (ast.Import, ast.ImportFrom)):
                    env |= set(scope.bindings([n]))
                elif isinstance(n, ast.Delete):
                    env -= {
                        v.id
                        for v in ast.walk(n)
                        if isinstance(v, ast.Name) and isinstance(v.ctx, ast.Del)
                    }
            return env

        def walk(func, ctx):
            if any(
                isinstance(
                    n,
                    (
                        ast.Nonlocal,
                        ast.Global,
                        ast.NamedExpr,
                        ast.Match,
                        ast.TryStar,
                        ast.While,
                        ast.AsyncWith,
                        ast.AsyncFor,
                    ),
                )
                for n in scope.ordinary(func.body)
            ):
                return
            block(func.body, ctx.known, ctx)

        walk(fn, frame)
        for i, s in enumerate(keys, 1):
            out[label + str(i)] = s
    return out


def bind(table, edits):
    require(type(edits) is list and 1 <= len(edits) <= 3, "change_count")
    bound = []
    for e in edits:
        require(
            type(e) is dict
            and set(e) == {"at", "new"}
            and type(e["at"]) is str
            and e["at"] in table
            and type(e["new"]) is str,
            "invalid_anchor",
        )
        bound.append(dict(**e, proof=table[e["at"]].proof))
    return bound


def expand(slot, raw):
    text = raw.strip()
    require(
        text and len(raw.encode()) <= 1536 and not any(ord(c) < 32 for c in raw), "compile_error"
    )
    tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    require(not any(t.type == tokenize.COMMENT for t in tokens), "compile_error")
    macros = dict(slot.ctx.keys)
    macros = {k: repr(v) for k, v in macros.items() if k not in slot.available}
    if "OLD" not in slot.available | slot.ctx.local and slot.role != "keywords":
        macros["OLD"] = "(" + slot.raw + ")"
    for t in reversed(tokens):
        if t.type == tokenize.NAME and t.string in macros:
            text = text[: t.start[1]] + macros[t.string] + text[t.end[1] :]
    require(len(text.encode()) <= 3072, "edit limit")
    return text


def replacement(s, raw):
    try:
        text = expand(s, raw)
        if s.role == "keywords":
            extra = ast.parse("f(" + text + ")", mode="eval").body
            require(
                isinstance(extra, ast.Call)
                and ast.unparse(extra.func) == "f"
                and extra.keywords
                and not extra.args,
                "signature_mismatch",
            )
            new = ast.Call(s.node.func, s.node.args, [*s.node.keywords, *extra.keywords])
            scope.accepted(s.sig, new)
            for k in extra.keywords:
                require(not k.arg.startswith("__"), "protected_effect")
                scope.validate(s.ctx, s.available, ast.Constant(None), k.value)
            prefix = s.raw[:-1]
            sep = (
                ", "
                if (s.node.args or s.node.keywords) and not prefix.rstrip().endswith(",")
                else ""
            )
            text = prefix + sep + text + ")"
        else:
            new = ast.parse(text, mode="eval").body
            require(
                not isinstance(new, ast.Tuple) or text.startswith("(") and text.endswith(")"),
                "compile_error",
            )
            scope.validate(s.ctx, s.available, s.node, new)
            if s.role == "iterable":
                # Only deduplicate the current collection. No arbitrary replacement of a loop.
                wrapper = new
                if (
                    isinstance(wrapper, ast.Call)
                    and ast.unparse(wrapper.func) == "list"
                    and len(wrapper.args) == 1
                    and not wrapper.keywords
                ):
                    wrapper = wrapper.args[0]
                require(
                    isinstance(wrapper, ast.Call)
                    and ast.unparse(wrapper.func) in {"set", "dict.fromkeys"}
                    and not wrapper.keywords
                    and len(wrapper.args) == 1
                    and ast.dump(wrapper.args[0]) == ast.dump(s.node),
                    "protected_effect",
                )
        require(ast.dump(s.node) != ast.dump(new), "unchanged")
        return text, new
    except (SyntaxError, tokenize.TokenError, UnicodeError, RecursionError, OverflowError) as exc:
        raise ValueError("compile_error") from exc


class Project(ast.NodeTransformer):
    def __init__(self, targets):
        self.targets = targets

    def visit(self, n):
        if isinstance(n, ast.expr):
            key = (type(n), position(n))
            if key in self.targets:
                return self.targets.pop(key)
        return super().visit(n)


def apply(repo, sites, plan):
    require(type(plan) is list and 1 <= len(plan) <= 3, "change_count")
    table = catalog(repo, sites)
    group = {}
    seen = set()
    labels = set()
    for e in plan:
        require(
            type(e) is dict
            and set(e) == {"at", "new", "proof"}
            and type(e["at"]) is str
            and type(e["new"]) is str
            and e["at"] in table,
            "stale_anchor",
        )
        key = e["at"]
        s = table[key]
        require(canonical_json(e["proof"]) == canonical_json(s.proof), "stale_anchor")
        require(key not in seen, "duplicate_anchor")
        seen.add(key)
        require(not s.ctx.nested or len(plan) == 1, "nested_scope")
        same = group.setdefault(s.proof["path"], [])
        require(all(s.end <= a.start or a.end <= s.start for a, _, _ in same), "overlapping_edits")
        same.append((s, *replacement(s, e["new"])))
        labels.add(key[0])

    changes, modules, diff = {}, {}, []
    for path, items in sorted(group.items()):
        data = repo.files[path]
        original = data.decode()
        targets = {(type(s.node), position(s.node)): new for s, _, new in items}
        expected = Project(targets).visit(ast.parse(original))
        require(not targets, "stale_anchor")
        for slot, text, _ in sorted(items, key=lambda row: -row[0].start):
            data = data[: slot.start] + text.encode() + data[slot.end :]
        updated = data.decode()
        try:
            compile(updated, "<proposal>", "exec", dont_inherit=True)
            require(ast.dump(ast.parse(updated)) == ast.dump(expected), "outside_expression")
        except (SyntaxError, RecursionError, OverflowError) as exc:
            raise ValueError("compile_error") from exc
        modules[path] = data
        diff.extend(
            unified_diff(
                original.splitlines(True), updated.splitlines(True), "a/" + path, "b/" + path
            )
        )
    for label in sorted(labels):
        cite = sites[label]
        source = repo.files[cite["path"]]
        start, end = cite["start"] - 1, cite["end"]
        pos = offsets(source)
        part = b"\n".join(source.split(b"\n")[start:end])
        for s, text, _ in sorted(group[cite["path"]], key=lambda row: -row[0].start):
            if start < s.proof["position"][0] <= end:
                part = part[: s.start - pos[start]] + text.encode() + part[s.end - pos[start] :]
        require(len(part) <= 8192, "edit limit")
        changes[label] = dedent(part.decode())
    patch = "".join(diff)
    require(0 < len(patch.encode()) <= 16384, "diff limit")
    return changes, modules, patch
