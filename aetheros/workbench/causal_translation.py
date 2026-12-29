"""Translate an observed domain error at the call site. No arbitrary handler generation."""

import ast
from copy import deepcopy
from difflib import unified_diff
import re
from textwrap import indent

from aetheros.history.admission import require
from aetheros.history.fourteen_trace import failures
from . import atomic_edit as edit, causal_scope as scope, edit_policy, reliable_agent
from .causal_evidence import Profile
from .edit_policy import check, EditError


def _domain(module, original, caught, raised):
    """Only a specific parser error and an already raised local marker class."""
    imports = {
        a.asname or a.name for n in module.body if isinstance(n, ast.ImportFrom) for a in n.names
    }
    classes = {n.name: n for n in module.body if isinstance(n, ast.ClassDef)}
    plain = classes.get(raised)
    allowed = {"ValueError", "TypeError", "UnicodeError"}
    check(
        caught != raised
        and caught
        not in {
            "Exception",
            "BaseException",
            "OSError",
            "RuntimeError",
            "NameError",
            "AssertionError",
        }
        and re.fullmatch(r"[A-Z][A-Za-z0-9_]*", caught)
        and caught in (allowed | imports | classes.keys())
        and plain
        and not plain.decorator_list
        and not plain.keywords
        and len(plain.bases) == 1
        and isinstance(plain.bases[0], ast.Name)
        and plain.bases[0].id in allowed
        and all(
            isinstance(n, ast.Pass)
            or isinstance(n, ast.Expr)
            and isinstance(n.value, ast.Constant)
            and isinstance(n.value.value, str)
            for n in plain.body
        )
        and not (
            {caught, raised}
            & (
                scope.eleven_patch.bindings(original)
                | {a.arg for a in ast.walk(original.args) if isinstance(a, ast.arg)}
            )
        )
        and any(
            isinstance(n, ast.Raise)
            and isinstance(n.exc, ast.Call)
            and isinstance(n.exc.func, ast.Name)
            and n.exc.func.id == raised
            for n in ast.walk(original)
        ),
        "policy",
        "unknown_exception",
    )


def _change(old, module, line, caught, raised, source):
    _domain(module, old, caught, raised)
    site = next((s for s in old.body if s.lineno == line), None)
    check(
        isinstance(site, ast.Assign)
        and len(site.targets) == 1
        and isinstance(site.targets[0], ast.Name)
        and site.end_lineno == line
        and isinstance(site.value, ast.Call)
        and isinstance(site.value.func, ast.Name)
        and sum(isinstance(n, ast.Call) for n in ast.walk(site)) == 1
        and not any(
            isinstance(
                n,
                (
                    ast.Lambda,
                    ast.NamedExpr,
                    ast.Starred,
                    ast.GeneratorExp,
                    ast.ListComp,
                    ast.DictComp,
                    ast.SetComp,
                ),
            )
            for n in ast.walk(site)
        ),
        "scope",
        "invalid_anchor",
    )
    # No free-text message. Preserve the original exception as the implicit context.
    statement = source.splitlines()[line - 1].lstrip()
    change = f"try:\n    {statement}\nexcept {caught}:\n    raise {raised}"
    return dict(op="replace", at=f"A:{line}", new=change)


def _bindings(fn, known):
    """Definite-assignment analysis only. Never emit or execute the lowered tree.

    On a normal exit from a flat unpack, every target is bound. On failure
    the handler still starts with the pre-assignment environment. Keep the
    single RHS read ahead of all stores. Unknown targets fail closed.
    """
    view = deepcopy(fn)
    for node in ast.walk(view):
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if isinstance(target, (ast.List, ast.Tuple)):
            check(
                bool(target.elts) and all(isinstance(n, ast.Name) for n in target.elts),
                "policy",
                "unbound_local",
            )
            node.targets = list(target.elts)
    return scope._analyze(view, known)


def render(repo, sites, edits):
    """The new handler has only a raise, so the assignment holds on every normal exit."""
    check(
        len(edits) == 1
        and edits[0]["op"] == "replace"
        and re.fullmatch(r"A:[1-9]\d*", edits[0]["at"]),
        "scope",
        "translation_shape",
    )
    line = int(edits[0]["at"][2:])
    site = sites["A"]
    path = site["path"]
    text = repo.files[path].decode()
    module = edit.parse(text)
    sources = edit.sources(repo, sites)
    old = edit.function(sources["A"])
    code = edit._edits(sources, edits)
    changed = edit.function(code["A"])
    block = next((s for s in changed.body if s.lineno == line), None)
    check(isinstance(block, ast.Try) and len(block.handlers) == 1, "scope", "translation_shape")
    handler = block.handlers[0]
    check(
        isinstance(handler.type, ast.Name)
        and len(handler.body) == 1
        and isinstance(handler.body[0], ast.Raise)
        and isinstance(handler.body[0].exc, ast.Name),
        "scope",
        "translation_shape",
    )
    canonical = _change(old, module, line, handler.type.id, handler.body[0].exc.id, sources["A"])
    check(edits == [canonical], "scope", "translation_shape")
    # Enforce an exact subtree replacement, including the exception's cause.
    expected = deepcopy(old)
    index = next(i for i, n in enumerate(old.body) if n.lineno == line)
    wrapper = ast.parse(canonical["new"]).body[0]
    check(
        len(wrapper.body) == 1 and ast.dump(wrapper.body[0]) == ast.dump(old.body[index]),
        "scope",
        "translation_shape",
    )
    expected.body[index] = wrapper
    check(ast.dump(expected) == ast.dump(changed), "scope", "translation_shape")
    try:
        edit_policy.validate(old, changed, module, site["symbol"].rpartition(".")[0])
    except EditError as exc:
        if exc.code != "unbound_local":
            raise
    known = edit_policy._globals(module) | edit_policy.PURE
    before, after = (_bindings(fn, known) for fn in (old, changed))
    check(line in before and after.get(line) == before[line], "policy", "unbound_local")
    start, end = site["start"], site["end"]
    original = [
        n
        for n in ast.walk(module)
        if isinstance(n, ast.FunctionDef) and n.lineno == start and n.end_lineno == end
    ]
    check(len(original) == 1 and ast.dump(original[0]) == ast.dump(old), "scope", "bad_range")
    original[0].body = changed.body
    lines = text.split("\n")
    margin = lines[start - 1][: len(lines[start - 1]) - len(lines[start - 1].lstrip())]
    lines[start - 1 : end] = indent(code["A"], margin).split("\n")
    updated = "\n".join(lines)
    check(ast.dump(edit.parse(updated)) == ast.dump(module), "scope", "module_drift")
    patch = "".join(
        unified_diff(text.splitlines(True), updated.splitlines(True), "a/" + path, "b/" + path)
    )
    check(0 < len(patch.encode()) <= edit.LIMIT, "scope", "diff_limit")
    return code, {path: updated.encode()}, patch


def find(repo, ticket, hit):
    parent = hit["observations"]
    require(
        reliable_agent._confirmed(parent, len(ticket.inputs))
        and len(ticket.expected) == len(ticket.actual) == len(parent)
        and not failures(parent, ticket.actual),
        "unverified public parent",
    )
    sources = edit.sources(repo, hit["sites"])
    p = Profile(sources, parent, ticket.expected, ticket.issue)
    if not p.stable or not p.failed or len(p.origins) != 1:
        return None
    at, cases = next(iter(p.origins.items()))
    if (
        not at.startswith("A:")
        or set(p.failed) != cases
        or at not in p.ranked
        or not p.visits[at].intersection(p.stable)
    ):
        return None
    first = p.failed[0]
    actual, target = ticket.actual[first], ticket.expected[first]
    if (
        actual[0] != "error"
        or target[0] != "error"
        or any(ticket.actual[i] != actual or ticket.expected[i] != target for i in p.failed)
        or not any(ticket.actual[i][0] == "value" for i in p.stable if i in p.visits[at])
    ):
        return None
    line = int(at[2:])
    if any(
        [n for n, event, tag in parent[i]["events"] if event == "exception" and tag == actual[1]]
        != [line]
        for i in p.failed
    ):
        return None
    try:
        path = hit["sites"]["A"]["path"]
        module = edit.parse(repo.files[path].decode())
        item = _change(p.flow.functions["A"], module, line, actual[1], target[1], sources["A"])
        code, modules, diff = render(repo, hit["sites"], [item])
    except (EditError, ValueError, TypeError, RecursionError, SyntaxError, OverflowError):
        return None
    return dict(
        kind="translate_error",
        at=at,
        source=actual[1],
        target=target[1],
        proposal=dict(code=code, modules=modules, diff=diff, edits=[item], repairs=[]),
    )


def siblings(repo, tasks, trace):
    """Compose two publicly demonstrated translations of a common parser error.

    A caller has to provide a separate contract and parent reproduction for
    *each* entry. Never expand a single report into a module-wide replacement.
    """
    from .execution_context import bundle

    require(len(tasks) == 2, "need two independent contracts")
    sites = {key: h["sites"]["A"] for key, (_, h) in zip("AB", tasks)}
    inputs = edit.sources(repo, sites)
    path = sites["A"]["path"]
    require(
        all(site["path"] == path and "." not in site["symbol"] for site in sites.values()),
        "need separate top-level functions of one module",
    )
    require(sites["A"]["symbol"] != sites["B"]["symbol"], "same entry")
    candidates = []
    causes = set()
    for key, (ticket, hit) in zip("AB", tasks):
        option = find(repo, ticket, hit)
        if not option:
            return None
        old = edit.function(inputs[key])
        stmt = next(n for n in old.body if n.lineno == int(option["at"][2:]))
        callee = stmt.value.func.id
        if (
            callee in scope.eleven_patch.bindings(old)
            or any(isinstance(n, ast.arg) and n.arg == callee for n in ast.walk(old.args))
            or callee in {s["symbol"] for s in sites.values()}
        ):
            return None
        causes.add((option["source"], callee))
        candidates.append(option["proposal"])
    if len(causes) != 1:
        return None
    for (ticket, hit), candidate in zip(tasks, candidates):
        result = trace(
            bundle(repo, hit, candidate["code"]), ticket.driver(hit["sites"]["A"]), ticket.inputs
        )
        if not reliable_agent._confirmed(result, len(ticket.inputs)) or failures(
            result, ticket.expected
        ):
            return None

    # The exact individual handlers, including definite assignment on the
    # normal paths, have already passed render(). Compare the combined AST.
    text = repo.files[path].decode()
    tree = edit.parse(text)
    nodes = {n.lineno: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    lines = text.split("\n")
    for site, patch in sorted(
        zip(sites.values(), candidates), key=lambda x: x[0]["start"], reverse=True
    ):
        node = nodes.get(site["start"])
        require(
            node and node.end_lineno == site["end"] and node.name == site["symbol"], "wrong context"
        )
        code = patch["code"]["A"]
        node.body = edit.function(code).body
        lines[node.lineno - 1 : node.end_lineno] = code.split("\n")
    final = "\n".join(lines)
    check(ast.dump(edit.parse(final)) == ast.dump(tree), "scope", "module_drift")
    diff = "".join(
        unified_diff(text.splitlines(True), final.splitlines(True), "a/" + path, "b/" + path)
    )
    check(0 < len(diff.encode()) <= edit.LIMIT, "scope", "diff_limit")
    return dict(modules={path: final.encode()}, diff=diff, singles=candidates)
