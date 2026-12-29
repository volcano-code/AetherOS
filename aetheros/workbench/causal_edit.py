"""R5-03. Localized edits. Keep the original checks for effects, imports and scope."""

import ast
from copy import deepcopy
from difflib import unified_diff
from textwrap import dedent, indent

from . import atomic_edit, causal_scope
from .causal_flow import conditional_owners

from . import reliable_edit as editor
from .edit_policy import check, EditError


def _predicate(source, stmt, change, repairs, owner=None):
    """Patch the expression only, including multi-line tests and inline comments."""
    candidate = editor._parse(change["new"]).body
    check(len(candidate) == 1 and type(stmt) is type(candidate[0]), "scope", "invalid_header")
    test = candidate[0].test
    check(not editor._trivial(test), "policy", "constant_guard")
    old = stmt.test
    text = ast.get_source_segment(change["new"], test)
    check(text and "\n" not in text, "scope", "invalid_header")
    lines = source.split("\n")
    # Python AST columns are UTF-8 byte offsets. Preserve both delimiters,
    # trailing comments, the entire suite and all alternate branches.
    start = lines[old.lineno - 1].encode()[: old.col_offset].decode()
    end = lines[old.end_lineno - 1].encode()[old.end_col_offset :].decode()
    span = owner or stmt
    fragment = (
        lines[span.lineno - 1 : old.lineno - 1]
        + [start + text + end]
        + lines[old.end_lineno : span.end_lineno]
    )
    fresh = dedent("\n".join(fragment))
    target = deepcopy(span)
    selected = next(
        n for n in ast.walk(target) if isinstance(n, type(stmt)) and n.lineno == stmt.lineno
    )
    selected.test = test
    parsed = ast.parse(fresh).body
    check(len(parsed) == 1 and ast.dump(parsed[0]) == ast.dump(target), "scope", "predicate_drift")
    return dict(at=change["at"], op="replace", new=fresh), [*repairs, "predicate_span"]


def _guard(source, stmt, reply):
    """A before edit is a single conditional exit, never an arbitrary suite."""
    new = dedent(reply["python"].strip("\n")).strip()
    check(not editor.CONTAMINATION.search(new), "response", "mixed_output")
    parsed = ast.parse(new).body
    check(len(parsed) == 1 and isinstance(parsed[0], ast.If), "scope", "guard_drift")
    cond = parsed[0]
    check(
        not cond.orelse
        and len(cond.body) == 1
        and isinstance(cond.body[0], (ast.Raise, ast.Return, ast.Break, ast.Continue)),
        "scope",
        "guard_drift",
    )
    check(
        not editor._trivial(cond.test)
        and any(isinstance(n, ast.Name) for n in ast.walk(cond.test)),
        "policy",
        "constant_guard",
    )
    action = cond.body[0]
    if isinstance(action, ast.Return) and action.value:
        check(
            not any(
                isinstance(n, (ast.Yield, ast.YieldFrom))
                for n in ast.walk(atomic_edit.function(source))
            ),
            "policy",
            "generator_guard",
        )
    check(ast.dump(stmt) != ast.dump(action), "policy", "ineffective")
    return dict(at=reply["at"], op="before", new=new), []


def normalize(sources, reply):
    tag, _, line = reply["at"].partition(":")
    source = sources[tag]
    branches = conditional_owners(source)
    if line in branches:
        owner, part = branches[line]
        raw = reply["python"].strip()
        check(
            raw.startswith(("elif ", "if "))
            and raw.endswith(":")
            and "\n" not in raw
            and not editor.CONTAMINATION.search(raw)
            and reply.get("op", "replace") == "replace",
            "scope",
            "invalid_header",
        )
        header = "if " + raw.split(" ", 1)[1]
        return _predicate(
            source, part, dict(at=tag + ":" + str(owner.lineno), new=header), ["elif"], owner
        )
    stmt = editor._statement(source, line)
    # The model supplies just a line and Python. A complete conditional exit
    # before a simple statement is distinct from a replacement header.
    if "op" not in reply:
        raw = dedent(reply["python"].strip("\n")).strip()
        if raw.startswith(("if ", "while ")) and not raw.endswith(":"):
            try:
                nodes = ast.parse(raw).body
            except SyntaxError:
                nodes = []
            if len(nodes) == 1 and isinstance(nodes[0], (ast.If, ast.While)):
                node = nodes[0]
                if isinstance(stmt, (ast.If, ast.While)):
                    check(
                        type(node) is type(stmt)
                        and not node.orelse
                        and [ast.dump(n) for n in node.body] == [ast.dump(n) for n in stmt.body],
                        "scope",
                        "preserve_suite",
                    )
                    prefix = "if " if isinstance(stmt, ast.If) else "while "
                    header = prefix + ast.get_source_segment(raw, node.test) + ":"
                    return _predicate(
                        source, stmt, dict(at=reply["at"], new=header), ["unchanged_body"]
                    )
                if (
                    isinstance(node, ast.If)
                    and len(node.body) == 1
                    and isinstance(node.body[0], (ast.Return, ast.Raise, ast.Break, ast.Continue))
                ):
                    return _guard(source, stmt, reply)
    if reply.get("op") == "before":
        return _guard(source, stmt, reply)
    check(reply.get("op", "replace") == "replace", "scope", "unknown_operation")
    change, repairs = editor.normalize(sources, dict(at=reply["at"], python=reply["python"]))
    if change["op"] == "header" and isinstance(stmt, (ast.If, ast.While)):
        return _predicate(source, stmt, change, repairs)
    return change, repairs


STRICT = {ast.Lt: "<", ast.Gt: ">", ast.LtE: "<=", ast.GtE: ">="}
INVERT = {"<": ">=", ">": "<=", "<=": ">", ">=": "<"}


def _comparison(test):
    # Only the last condition in a conjunction can change. A different
    # short-circuit prefix could evaluate a previously unreachable call.
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And):
        test = test.values[-1]
    negative = isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not)
    comp = test.operand if negative else test
    check(
        isinstance(comp, ast.Compare) and len(comp.ops) == 1 and type(comp.ops[0]) in STRICT,
        "policy",
        "loop_boundary",
    )
    op = STRICT[type(comp.ops[0])]
    return comp.left, INVERT[op] if negative else op, comp.comparators[0]


def _narrow(old, new):
    """Admit just a tighter ordering boundary under ordinary scalar comparisons.

    This is a syntactic restriction. Python operator overloading can still
    change behavior, so the isolated execution deadline always applies.
    """
    left, op, right = _comparison(old.test)
    if isinstance(new.test, ast.BoolOp) and isinstance(new.test.op, ast.And) and len(op) == 2:
        terms = new.test.values
        rest = terms[0] if len(terms) == 2 else ast.BoolOp(op=ast.And(), values=terms[:-1])
        guard = terms[-1]
        if ast.dump(rest) == ast.dump(old.test):
            # An extra inequality on the same simple operands may exclude
            # equality. It must not evaluate an extra call or attribute.
            check(
                isinstance(guard, ast.Compare)
                and len(guard.ops) == 1
                and isinstance(guard.ops[0], ast.NotEq)
                and ast.dump(left) == ast.dump(guard.left)
                and ast.dump(right) == ast.dump(guard.comparators[0])
                and all(
                    isinstance(
                        n,
                        (
                            ast.Name,
                            ast.Constant,
                            ast.Load,
                            ast.Subscript,
                            ast.UnaryOp,
                            ast.USub,
                            ast.Compare,
                            ast.NotEq,
                        ),
                    )
                    for n in ast.walk(guard)
                ),
                "policy",
                "loop_boundary",
            )
            return
    a, changed, b = _comparison(new.test)
    check(ast.dump(left) == ast.dump(a) and op[0] == changed[0], "policy", "loop_boundary")
    if ast.dump(right) == ast.dump(b):
        check(len(op) == 2 and len(changed) == 1, "policy", "loop_boundary")
    else:
        check(
            isinstance(right, ast.Constant)
            and isinstance(b, ast.Constant)
            and type(right.value) is int
            and type(b.value) is int
            and op == changed
            and b.value == right.value + (1 if op == ">" else -1),
            "policy",
            "loop_boundary",
        )

    def prefix(node):
        if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.And):
            return [ast.dump(x) for x in node.values[:-1]]
        return []

    check(prefix(old.test) == prefix(new.test), "policy", "loop_boundary")


def _conditional(repo, sites, edits, reason):
    # Accept a proven fallthrough scope for if, or tighten a while boundary.
    # No second change to a nested body or alternate exit is allowed.
    check(len(edits) == 1 and edits[0]["op"] == "replace", "policy", reason)
    edit = edits[0]
    label, _, line = edit["at"].partition(":")
    site = sites[label]
    original = atomic_edit.sources(repo, sites)
    code = atomic_edit._edits(original, edits)
    expected = atomic_edit.function(original[label])
    actual = atomic_edit.function(code[label])
    check(actual.end_lineno == len(code[label].split("\n")), "scope", "trailing_text")

    kind = ast.If if reason == "unbound_local" else ast.While

    def conditional(tree):
        matches = [x for x in ast.walk(tree) if isinstance(x, kind) and x.lineno == int(line)]
        check(len(matches) == 1, "policy", reason)
        return matches[0]

    old, new = conditional(expected), conditional(actual)
    path = site["path"]
    before = repo.files[path].decode()
    module = atomic_edit.parse(before)
    if kind is ast.While:
        _narrow(old, new)
    else:
        check(not editor._trivial(new.test), "policy", "constant_guard")
        check(editor._key(expected) != editor._key(actual), "policy", "ineffective")
        causal_scope.definite(
            expected, actual, module, site["symbol"].rpartition(".")[0], int(line)
        )
    old.test = deepcopy(new.test)
    check(ast.dump(expected) == ast.dump(actual), "scope", "predicate_drift")
    targets = [
        x
        for x in ast.walk(module)
        if isinstance(x, kind) and x.lineno == site["start"] + int(line) - 1
    ]
    check(len(targets) == 1, "scope", "loop_drift")
    targets[0].test = deepcopy(new.test)
    raw = repo.excerpt(site)
    margin = raw[: len(raw) - len(raw.lstrip())]
    lines = before.split("\n")
    lines[site["start"] - 1 : site["end"]] = indent(code[label], margin).split("\n")
    after = "\n".join(lines)
    check(ast.dump(atomic_edit.parse(after)) == ast.dump(module), "scope", "module_drift")
    patch = "".join(
        unified_diff(before.splitlines(True), after.splitlines(True), "a/" + path, "b/" + path)
    )
    check(0 < len(patch.encode()) <= atomic_edit.LIMIT, "scope", "diff_limit")
    editor._roundtrip(before, after, path, patch)
    return code, {path: after.encode()}, patch


def _defaults(old, new):
    # A default provider in an optional parameter fallback is observable
    # behavior. Retain its callable when revising the empty-input case.
    args = old.args
    items = list(zip(reversed(args.posonlyargs + args.args), reversed(args.defaults)))
    items += list(zip(args.kwonlyargs, args.kw_defaults))
    optional = {a.arg for a, d in items if isinstance(d, ast.Constant) and d.value is None}
    if not optional:
        return
    retained = {ast.dump(n.func) for n in ast.walk(new) if isinstance(n, ast.Call)}
    for node in ast.walk(old):
        if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or) and len(node.values) == 2:
            first, second = node.values
            if (
                isinstance(first, ast.Name)
                and first.id in optional
                and isinstance(second, ast.Call)
            ):
                check(ast.dump(second.func) in retained, "policy", "lost_default_provider")


def render(repo, sites, edits):
    try:
        result = editor.render(repo, sites, edits)
    except EditError as exc:
        if exc.code not in ("protected_effect", "unbound_local"):
            raise
        result = _conditional(repo, sites, edits, exc.code)
    for tag, original in atomic_edit.sources(repo, sites).items():
        if tag in result[0]:
            _defaults(atomic_edit.function(original), atomic_edit.function(result[0][tag]))
    return result


def build(repo, sites, sources, reply, *, prepared=None):
    try:
        prepared = prepared or normalize(sources, reply)
        try:
            result = editor.build(repo, sites, sources, reply, prepared=prepared)
            for tag, text in result["code"].items():
                _defaults(atomic_edit.function(sources[tag]), atomic_edit.function(text))
            return result
        except EditError as exc:
            if exc.code not in ("protected_effect", "unbound_local"):
                raise
            edit, repairs = prepared
            code, modules, patch = _conditional(repo, sites, [edit], exc.code)
            _defaults(
                atomic_edit.function(sources[edit["at"][0]]),
                atomic_edit.function(code[edit["at"][0]]),
            )
            return dict(
                edits=[edit],
                repairs=[
                    *repairs,
                    "loop_boundary" if exc.code == "protected_effect" else "normal_exit",
                ],
                code=code,
                modules=modules,
                diff=patch,
            )
    except EditError:
        raise
    except (
        TypeError,
        ValueError,
        SyntaxError,
        OverflowError,
        RecursionError,
        IndexError,
        KeyError,
        StopIteration,
    ) as exc:
        raise EditError("syntax", "compile_error") from exc
