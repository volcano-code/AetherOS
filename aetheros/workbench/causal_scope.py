"""Definite bindings on normal exits of a restricted Python subset.

Used only for a single predicate after the standard policy rejected lexical
availability. Unsupported statements, nested scopes and uncertain finalization
fail closed. No synthetic locals are added to either function.
"""

import ast

from aetheros.history import eleven_patch
from . import edit_policy
from .edit_policy import check, EditError


def _join(*paths):
    returning = [x for x in paths if x is not None]
    return set.intersection(*returning) if returning else None


def _analyze(fn, globals_):
    params = {a.arg for a in ast.walk(fn.args) if isinstance(a, ast.arg)}
    stores = eleven_patch.bindings(fn)
    names = globals_ - stores
    seen = {}

    def read(expr, env):
        if expr is not None:
            try:
                eleven_patch.lexicals([ast.Expr(value=expr)], names | env, stores)
            except ValueError as e:
                raise EditError("policy", str(e)) from e

    def block(stmts, initial):
        if initial is None:
            return None
        env = set(initial)
        for node in stmts:
            if env is None:
                break
            seen.setdefault(node.lineno, env.copy()).intersection_update(env)
            if isinstance(node, ast.If):
                read(node.test, env)
                env = _join(block(node.body, env), block(node.orelse, env))
            elif isinstance(node, ast.Try):
                check(not node.finalbody, "policy", "unbound_local")
                normal = block(node.orelse, block(node.body, env))
                paths = [normal]
                for handler in node.handlers:
                    # A named exception is cleared after the handler. This
                    # narrow proof makes no claims for those functions.
                    check(not handler.name, "policy", "unbound_local")
                    read(handler.type, env)
                    paths.append(block(handler.body, env))
                env = _join(*paths)
            elif isinstance(node, ast.Assign):
                read(node.value, env)
                for target in node.targets:
                    check(isinstance(target, ast.Name), "policy", "unbound_local")
                    env.add(target.id)
            elif isinstance(node, ast.Return):
                read(node.value, env)
                env = None
            elif isinstance(node, ast.Raise):
                read(node.exc, env)
                read(node.cause, env)
                env = None
            elif isinstance(node, ast.Expr):
                read(node.value, env)
            elif not isinstance(node, ast.Pass):
                raise EditError("policy", "unbound_local")
        return env

    check(
        not any(
            isinstance(n, (ast.NamedExpr, *eleven_patch.NESTED))
            for s in fn.body
            for n in ast.walk(s)
        ),
        "policy",
        "unbound_local",
    )
    block(fn.body, params)
    return seen


def definite(old, new, module, owner, line):
    """Retain all standard signature, effect, call, attribute and name restrictions."""
    check(any(isinstance(n, ast.Try) for n in ast.walk(old)), "policy", "unbound_local")
    try:
        edit_policy.validate(old, new, module, owner)
    except EditError as error:
        if error.code != "unbound_local":
            raise
    else:
        raise EditError("policy", "unexpected_scope_fallback")
    visible = edit_policy._globals(module)
    original = {n.id for n in ast.walk(old) if isinstance(n, ast.Name)}
    known = visible | edit_policy.PURE | (original - eleven_patch.bindings(old))
    before = _analyze(old, known)
    after = _analyze(new, known)
    check(line in before and before[line] == after.get(line), "policy", "unbound_local")
