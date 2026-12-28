"""Static edit limits for trusted Python projects. Execution still needs a separate sandbox."""

import ast
from collections import Counter
from copy import copy

from aetheros.history import eleven_patch as prior

PURE = prior.BUILTINS | {"StopIteration", "ZeroDivisionError", "ArithmeticError", "OverflowError"}
METHODS = prior.METHODS | {"utcoffset", "fromkeys"}
PROTECTED = (
    ast.Import,
    ast.ImportFrom,
    ast.Global,
    ast.Nonlocal,
    ast.Delete,
    ast.NamedExpr,
    ast.With,
    ast.AsyncWith,
    ast.Await,
    ast.ClassDef,
    ast.FunctionDef,
    ast.AsyncFunctionDef,
)
DYNAMIC = {
    "eval",
    "exec",
    "open",
    "compile",
    "globals",
    "locals",
    "vars",
    "getattr",
    "setattr",
    "delattr",
    "input",
    "breakpoint",
    "print",
    "exit",
    "quit",
    "__import__",
}
IO = set(
    "open read readline readlines write writelines close save dump load request send recv connect remove unlink rename mkdir rmdir run call system popen spawn start execute exec create_subprocess_shell".split()
)


class EditError(ValueError):
    def __init__(self, layer, code):
        self.layer = layer
        self.code = code
        super().__init__(code)


def check(ok, layer, code):
    if not ok:
        raise EditError(layer, code)


def signature(fn):
    head = copy(fn)
    head.body = []
    return ast.dump(head)


def _imports(module):
    return {
        alias.asname or alias.name.split(".")[0]
        for node in ast.walk(module)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    }


def _local_lists(fn):
    counts = Counter(
        n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
    )
    params = {n.arg for n in ast.walk(fn.args) if isinstance(n, ast.arg)}
    return {
        s.targets[0].id
        for s in fn.body
        if isinstance(s, ast.Assign)
        and len(s.targets) == 1
        and isinstance(s.targets[0], ast.Name)
        and counts[s.targets[0].id] == 1
        and isinstance(s.value, ast.List)
        and s.targets[0].id not in params
    }


def _read_methods(module, owner):
    # Only a sibling method consisting of one expression over self and literals.
    result = set()
    classes = [s for s in module.body if isinstance(s, ast.ClassDef) and s.name == owner]
    if len(classes) != 1:
        return result
    for fn in classes[0].body:
        if not isinstance(fn, ast.FunctionDef) or fn.decorator_list or len(fn.body) != 1:
            continue
        ret = fn.body[0]
        if (
            not isinstance(ret, ast.Return)
            or [a.arg for a in fn.args.args] != ["self"]
            or fn.args.kwonlyargs
            or fn.args.posonlyargs
        ):
            continue
        if all(
            (not isinstance(n, ast.Name) or n.id == "self")
            and (not isinstance(n, ast.Attribute) or not n.attr.startswith("_"))
            and (
                not isinstance(n, ast.Call)
                or isinstance(n.func, ast.Attribute)
                and n.func.attr == "format"
                and not n.keywords
            )
            for n in ast.walk(ret)
        ):
            result.add(fn.name)
    return result


def _effects(fn, imports):
    lists = _local_lists(fn)
    effects = []

    def visit(node):
        if isinstance(node, PROTECTED):
            effects.append(ast.dump(node))
            return
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            target = node.value.func
            if (
                isinstance(target, ast.Attribute)
                and target.attr == "sort"
                and isinstance(target.value, ast.Name)
                and target.value.id in lists
            ):
                effects.append(ast.dump(target))
            else:
                effects.append(ast.dump(node.value))
        if isinstance(node, (ast.Subscript, ast.Attribute)) and isinstance(
            node.ctx, (ast.Store, ast.Del)
        ):
            if not (
                isinstance(node, ast.Subscript)
                and isinstance(node.slice, ast.Slice)
                and isinstance(node.value, ast.Name)
                and node.value.id in lists
                and isinstance(node.ctx, ast.Store)
            ):
                effects.append(ast.dump(node))
        if isinstance(node, ast.Call):
            target = node.func
            if (
                isinstance(target, ast.Name)
                and target.id in DYNAMIC | imports
                or isinstance(target, ast.Attribute)
                and (
                    target.attr in IO
                    or any(isinstance(n, ast.Name) and n.id in imports for n in ast.walk(target))
                )
                or not isinstance(target, (ast.Name, ast.Attribute))
            ):
                effects.append(ast.dump(node))
        if isinstance(node, (ast.While, ast.AsyncFor)):
            effects.append(ast.dump(node.test if isinstance(node, ast.While) else node.iter))
        if isinstance(node, ast.Name) and (node.id.startswith("__") or node.id in DYNAMIC):
            effects.append(ast.dump(node))
        if isinstance(node, ast.Attribute) and (node.attr.startswith("__") or node.attr in IO):
            effects.append(ast.dump(node))
        for child in ast.iter_child_nodes(node):
            visit(child)

    for stmt in fn.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            effects.append(signature(stmt))
        else:
            visit(stmt)
    return effects


def _top(node):
    for child in ast.iter_child_nodes(node):
        yield child
        if not isinstance(child, (*prior.NESTED, *prior.COMPS)):
            yield from _top(child)


def _globals(module):
    names = _imports(module)
    for n in _top(module):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(n.name)
        if isinstance(n, (ast.Assign, ast.AnnAssign)):
            names.update(prior.bindings(n))
    return names


def _calls(fn):
    return Counter(ast.dump(n.func) for n in ast.walk(fn) if isinstance(n, ast.Call))


def validate(old, new, module, owner):
    check(
        signature(old) == signature(new)
        and ast.get_docstring(old, clean=False) == ast.get_docstring(new, clean=False),
        "scope",
        "function_contract",
    )
    check(ast.dump(old) != ast.dump(new), "policy", "unchanged")
    a, b = list(ast.walk(old)), list(ast.walk(new))
    check(len(b) <= 3 * len(a) + 100, "policy", "excessive_change")
    imports = _imports(module)
    check(_effects(old, imports) == _effects(new, imports), "policy", "protected_effect")

    def nested(fn):
        return [s for s in fn.body if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef))]

    left, right = nested(old), nested(new)
    check(len(left) == len(right), "scope", "nested_scope")
    for before_fn, after_fn in zip(left, right):
        if ast.dump(before_fn) != ast.dump(after_fn):
            validate(before_fn, after_fn, module, "")
    check(
        sum(isinstance(n, (ast.For, ast.comprehension)) for n in b)
        <= 1 + sum(isinstance(n, (ast.For, ast.comprehension)) for n in a),
        "policy",
        "new_iteration",
    )
    before = _calls(old)
    after = _calls(new)
    args = {n.arg for n in ast.walk(old.args) if isinstance(n, ast.arg)}
    stores = prior.bindings(new)
    visible = _globals(module)
    allowed = PURE - visible - stores - args
    original = {n.id for n in a if isinstance(n, ast.Name)}
    check(
        not (stores - prior.bindings(old) - args) & (PURE | visible | original),
        "policy",
        "shadowed_name",
    )
    # Existing local functions can be called with corrected arguments. Unknown
    # callees may not be introduced just because their names occur as data.
    helpers = _read_methods(module, owner)
    methods = helpers | {n.attr for n in a if isinstance(n, ast.Attribute)}
    local = {n.name for n in module.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    for node in b:
        if isinstance(node, ast.Attribute):
            check(node.attr in methods | METHODS | prior.FIELDS, "policy", "unknown_attribute")
        if not isinstance(node, ast.Call):
            continue
        target = node.func
        if isinstance(target, ast.Name) and target.id in allowed:
            continue
        if isinstance(target, ast.Attribute) and target.attr in METHODS:
            continue
        if (
            isinstance(target, ast.Attribute)
            and isinstance(target.value, ast.Name)
            and target.value.id == "self"
            and target.attr in helpers
            and not (node.args or node.keywords)
        ):
            continue
        key = ast.dump(target)
        check(after[key] <= before[key], "policy", "new_call")
        if (
            isinstance(target, ast.Name)
            and target.id in local
            and not node.keywords
            and not any(isinstance(x, ast.Starred) for x in node.args)
        ):
            definitions = [
                f for f in module.body if isinstance(f, ast.FunctionDef) and f.name == target.id
            ]
            if len(definitions) == 1 and not definitions[0].decorator_list:
                params = definitions[0].args
                size = len(params.args) + len(params.posonlyargs)
                check(
                    size - len(params.defaults) <= len(node.args)
                    and (params.vararg or len(node.args) <= size),
                    "policy",
                    "call_arity",
                )
    known = (
        visible
        | args
        | allowed
        | (original - prior.bindings(old))
        | {n.name for n in a if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    )
    try:
        prior.lexicals(new.body, (known - stores) | args, stores)
    except ValueError as exc:
        raise EditError("policy", str(exc)) from exc
