"""Two evidence-bound edits for development. No model text becomes executable code.

Check the whole module against an independent AST transformation. As with
other editors, static validation does not replace approval and isolated tests.
"""

import ast
import difflib
import re

from . import pair_edit, patch_v2
from .admission import require


_FIELDS = {"action", "line", "value", "failed_assumption"}
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda,
           ast.comprehension, ast.Yield, ast.YieldFrom, ast.Global, ast.Nonlocal,
           ast.Await, ast.NamedExpr)


def _parse(text):
    tree = ast.parse(text)
    compile(tree, "<contract>", "exec", dont_inherit=True)
    return tree


def _target(module, cite):
    owner, _, name = cite["symbol"].rpartition(".")
    scopes = [module] if not owner else [c for c in module.body if isinstance(c, ast.ClassDef)
                                         and c.name == owner and not c.type_params]
    targets = [fn for scope in scopes for fn in scope.body if isinstance(fn, ast.FunctionDef)
               and fn.name == name and fn.lineno == cite["function_start"]]
    require(len(targets) == 1 and not targets[0].type_params
            and cite["end"] <= targets[0].end_lineno, "outside_function")
    fn = targets[0]
    require(not any(isinstance(node, _SCOPES) for stmt in fn.body for node in ast.walk(stmt)),
            "scope_change")
    return fn


def _direction(branch):
    test = branch.test
    require(isinstance(test, ast.Compare) and len(test.ops) == 1
            and isinstance(test.ops[0], (ast.Lt, ast.Gt))
            and test.lineno == test.end_lineno == branch.lineno, "invalid_comparison")
    left, right = test.left, test.comparators[0]
    require(isinstance(left, ast.Name) and isinstance(right, ast.Name)
            and left.id != right.id, "invalid_comparison")
    return (left.id, right.id) if isinstance(test.ops[0], ast.Lt) else (right.id, left.id)


def _params(fn):
    return {p.arg for p in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs)}


def _prefix(fn, target):
    """Only consider earlier statements in a suite that encloses this site."""
    parents = {child: parent for parent in ast.walk(fn) for child in ast.iter_child_nodes(parent)}
    while target is not fn:
        parent = parents[target]
        for _, field in ast.iter_fields(parent):
            if isinstance(field, list) and target in field:
                yield from (s for s in field[:field.index(target)] if isinstance(s, ast.stmt))
        target = parent


def _scaled(module, fn, parent, child):
    small, large = _direction(parent)
    params = _params(fn)
    require("round" not in patch_v2._bindings(module)
            and not any(isinstance(n, ast.alias) and n.name == "*" for n in ast.walk(module)),
            "shadowed_name")
    known = set(params)
    for stmt in _prefix(fn, parent):
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)) and stmt.value is not None:
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            known.update(n.id for t in targets for n in ast.walk(t)
                         if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
    require({small, large} <= known, "unknown_local")
    last = parent.body[-1]
    require(isinstance(last, ast.Assign) and isinstance(last.value, ast.Name), "unsafe_branch")
    size = last.value.id
    require(size in params - {small, large}
            and size not in patch_v2._bindings(ast.Module(body=fn.body, type_ignores=[])),
            "unknown_scale")
    # Compare exact statement trees. The branch code itself is never generated in the diff.
    for branch, lo, hi in ((parent, small, large), (child, large, small)):
        expected = ast.parse(f"{hi} = round(({hi} / {lo}) * {size})\n{lo} = {size}")
        require([ast.dump(n) for n in branch.body] == [ast.dump(n) for n in expected.body],
                "unsafe_branch")


def _compare(module, fn, lines, cite, line, value):
    require(value in ("<", ">"), "invalid_direction")
    pairs = [(node, node.orelse[0]) for node in ast.walk(fn) if isinstance(node, ast.If)
             and len(node.orelse) == 1 and isinstance(node.orelse[0], ast.If)
             and node.orelse[0].lineno == line]
    require(len(pairs) == 1, "expected_elif")
    parent, child = pairs[0]
    raw = lines[line-1]
    require(re.match(r"^ *elif\b", raw) and parent.col_offset == child.col_offset
            and cite["start"] <= parent.lineno, "expected_elif")
    require(_direction(parent) == _direction(child), "not_redundant")
    if len(parent.body) == 2:
        _scaled(module, fn, parent, child)
    else:
        for branch in (parent, child):
            require(len(branch.body) == 1 and isinstance(branch.body[0], ast.Return)
                    and branch.body[0].lineno > branch.lineno
                    and all(isinstance(n, (ast.Return, ast.Name, ast.Load, ast.Constant, ast.Tuple,
                                          ast.UnaryOp, ast.USub, ast.UAdd))
                            for n in ast.walk(branch.body[0])), "unsafe_branch")
    test = child.test
    current = "<" if isinstance(test.ops[0], ast.Lt) else ">"
    require(value != current, "unchanged_direction")
    # AST columns are UTF-8 byte offsets. Never search a comment for the operator.
    encoded = raw.encode()
    start, end = test.left.end_col_offset, test.comparators[0].col_offset
    require(encoded[start:end].count(current.encode()) == 1, "invalid_comparison")
    pos = encoded.index(current.encode(), start, end)
    lines[line-1] = (encoded[:pos] + value.encode() + encoded[pos+1:]).decode()
    test.ops = [ast.Lt() if value == "<" else ast.Gt()]


def _optional_container(annotation, kind):
    if not (isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr)
            and isinstance(annotation.right, ast.Constant) and annotation.right.value is None):
        return False
    base = annotation.left
    if not (isinstance(base, ast.Subscript) and isinstance(base.value, ast.Name)
            and base.value.id == kind):
        return False
    args = base.slice.elts if isinstance(base.slice, ast.Tuple) else [base.slice]
    return (len(args) == (2 if kind == "dict" else 1)
            and all(isinstance(n, (ast.Subscript, ast.Name, ast.Attribute, ast.Load, ast.Tuple,
                                   ast.BinOp, ast.BitOr)) for n in ast.walk(base.slice)))


def _names(module, fn, kind, *, groups):
    """Require one unconditional stdlib import and unshadowed type checks."""
    libraries = {"json", "re"} if groups else {"json"}
    protected = {"loads", "isinstance", kind} | ({"group", "search"} if groups else set())
    imports = [alias for stmt in module.body if isinstance(stmt, ast.Import) and stmt.lineno < fn.lineno
               for alias in stmt.names if alias.name in libraries and alias.asname is None]
    require(len(imports) == len(libraries) and {a.name for a in imports} == libraries, "missing_import")
    used = patch_v2._bindings(module)
    require(not used & {"isinstance", kind}, "shadowed_name")
    for node in ast.walk(module):
        if isinstance(node, ast.Name):
            used.add(node.id)
            require(node.id not in libraries or isinstance(node.ctx, ast.Load), "shadowed_name")
        if isinstance(node, ast.alias) and node not in imports:
            require(node.name != "*" and (node.asname or node.name.split(".")[0]) not in libraries,
                    "json_import")
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
                             ast.ExceptHandler, ast.MatchAs, ast.MatchStar)):
            require(node.name not in libraries, "shadowed_name")
        if isinstance(node, ast.arg):
            require(node.arg not in libraries, "shadowed_name")
        if isinstance(node, ast.MatchMapping):
            require(node.rest not in libraries, "shadowed_name")
        if isinstance(node, ast.Attribute) and not isinstance(node.ctx, ast.Load):
            require(node.attr not in protected, "shadowed_name")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            require(node.func.id not in {"exec", "eval", "globals", "locals", "vars",
                                         "setattr", "delattr"}, "dynamic_scope")
    for suffix in range(len(used) + 1):
        name = "_parsed_json" + (str(suffix) if suffix else "")
        if name not in used:
            return name
    raise ValueError("no_fresh_name")


def _loads(call):
    return (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
            and isinstance(call.func.value, ast.Name) and call.func.value.id == "json"
            and call.func.attr == "loads")


def _plain_data(node):
    """Preserve one existing input, never nest calls or evaluate an expression twice."""
    if isinstance(node, ast.Name):
        return True
    if isinstance(node, ast.Constant):
        return type(node.value) in (str, bytes)
    return (isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name)
            and isinstance(node.slice, ast.Slice)
            and all(isinstance(n, (ast.Slice, ast.Name, ast.Load, ast.Add, ast.Sub,
                                   ast.BinOp, ast.UnaryOp, ast.USub))
                    or (isinstance(n, ast.Constant) and type(n.value) is int)
                    for n in ast.walk(node.slice)))


def _match_group(fn, stmt, value):
    require(isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute)
            and value.func.attr == "group" and isinstance(value.func.value, ast.Name)
            and not value.keywords and len(value.args) == 1
            and isinstance(value.args[0], ast.Constant) and type(value.args[0].value) is int
            and value.args[0].value in (0, 1), "complex_call")
    name = value.func.value.id
    stores = [n for n in ast.walk(fn) if isinstance(n, ast.Name) and n.id == name
              and not isinstance(n.ctx, ast.Load)]
    require(1 <= len(stores) <= 4 and name not in patch_v2._bindings(fn.args)
            and not any(name in patch_v2._bindings(n) for n in ast.walk(fn)
                        if isinstance(n, (ast.alias, ast.MatchAs, ast.MatchStar, ast.MatchMapping)))
            and not any(isinstance(n, ast.ExceptHandler) and n.name == name for n in ast.walk(fn)),
            "ambiguous_match")
    if len(stores) > 1:
        return _repeated_search(fn, name, stores)
    assignments = [s for s in _prefix(fn, stmt) if isinstance(s, ast.Assign) and s.targets == stores]
    require(len(assignments) == 1, "missing_search")
    _search(assignments[0].value)


def _repeated_search(fn, name, stores):
    """Each fresh top-level search must own the immediately following guarded use."""
    definitions, uses = set(), set()
    for assignment, branch in zip(fn.body, fn.body[1:]):
        if not (isinstance(assignment, ast.Assign) and len(assignment.targets) == 1
                and assignment.targets[0] in stores):
            continue
        _search(assignment.value)
        require(isinstance(branch, ast.If) and isinstance(branch.test, ast.Name)
                and branch.test.id == name, "ambiguous_match")
        # The outer guard pass independently checks the argument and group index.
        group_calls = [n.value.args[0] for block in branch.body for n in ast.walk(block)
                       if isinstance(n, ast.Return) and _loads(n.value) and len(n.value.args) == 1
                       and isinstance(n.value.args[0], ast.Call)
                       and isinstance(n.value.args[0].func, ast.Attribute)
                       and n.value.args[0].func.attr == "group"
                       and isinstance(n.value.args[0].func.value, ast.Name)
                       and n.value.args[0].func.value.id == name]
        require(len(group_calls) == 1, "ambiguous_match")
        definitions.add(assignment.targets[0])
        uses.update((branch.test, group_calls[0].func.value))
    loads = {n for n in ast.walk(fn) if isinstance(n, ast.Name) and n.id == name
             and isinstance(n.ctx, ast.Load)}
    require(definitions == set(stores) and loads == uses, "ambiguous_match")


def _search(call):
    require(isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
            and isinstance(call.func.value, ast.Name) and call.func.value.id == "re"
            and call.func.attr == "search" and 2 <= len(call.args) <= 3
            and len(call.keywords) + len(call.args) <= 3
            and all(k.arg == "flags" for k in call.keywords)
            and all(_plain_data(arg) for arg in call.args[:2]), "missing_search")
    for flags in [*call.args[2:], *(k.value for k in call.keywords)]:
        require(all(isinstance(n, (ast.BitOr, ast.Load))
                    or isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr)
                    or isinstance(n, ast.Name) and n.id == "re"
                    or isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.attr.isupper()
                    or isinstance(n, ast.Constant) and type(n.value) is int
                    for n in ast.walk(flags)), "complex_call")


class _ExpectGuard(ast.NodeTransformer):
    def __init__(self, name, kind):
        self.name, self.kind = name, kind

    def visit_Return(self, node):
        if not _loads(node.value):
            return node
        name = self.name
        assign, checked = ast.parse(
            f"{name} = None\nreturn {name} if isinstance({name}, {self.kind}) else None"
        ).body
        assign.value = node.value
        return [assign, checked]


def _guard(module, fn, lines, cite, line, kind):
    require(kind in ("dict", "list") and _optional_container(fn.returns, kind), "wrong_annotation")
    require(all(isinstance(d, ast.Name) and d.id in {"classmethod", "staticmethod"}
                for d in fn.decorator_list), "dynamic_scope")
    nodes = [n for stmt in fn.body for n in ast.walk(stmt)]
    returns = [n for n in nodes if isinstance(n, ast.Return) and _loads(n.value)]
    require(1 <= len(returns) <= 4 and line in {n.lineno for n in returns}
            and sum(map(_loads, nodes)) == len(returns), "expected_direct_loads")
    groups = any(isinstance(arg, ast.Call) for stmt in returns for arg in stmt.value.args)
    name = _names(module, fn, kind, groups=groups)
    for stmt in sorted(returns, key=lambda n: n.lineno, reverse=True):
        call = stmt.value
        require(cite["start"] <= stmt.lineno == stmt.end_lineno <= cite["end"], "line_range")
        require(len(call.args) == 1 and not call.keywords, "complex_call")
        if not _plain_data(call.args[0]):
            _match_group(fn, stmt, call.args[0])
        pos = stmt.lineno-1
        raw = lines[pos].encode()
        margin = " " * stmt.col_offset
        require(raw.startswith((margin + "return ").encode())
                and re.fullmatch(rb" *(?:#.*)?", raw[stmt.end_col_offset:]), "standalone_return")
        expr = raw[call.col_offset:call.end_col_offset].decode()
        comment = raw[stmt.end_col_offset:].decode()
        lines[pos:pos+1] = [f"{margin}{name} = {expr}{comment}",
                            f"{margin}return {name} if isinstance({name}, {kind}) else None"]
    _ExpectGuard(name, kind).visit(fn)


def render(source: bytes, cite: dict, answer: dict) -> tuple[bytes, bytes]:
    """Render a single bounded operation against the approved parent revision."""
    try:
        text, _, _ = pair_edit._validate(source, cite)
        require(type(answer) is dict and answer.keys() == _FIELDS
                and all(type(v) is str for v in answer.values())
                and answer["action"] in ("compare", "guard")
                and len(answer["failed_assumption"]) <= 512 and answer["failed_assumption"].strip()
                and re.fullmatch("[1-9][0-9]{0,5}", answer["line"]), "invalid_action")
        line = int(answer["line"])
        require(cite["start"] <= line <= cite["end"], "line_range")
        module = _parse(text)
        fn = _target(module, cite)
        lines = text.split("\n")
        if answer["action"] == "compare":
            _compare(module, fn, lines, cite, line, answer["value"])
        else:
            _guard(module, fn, lines, cite, line, answer["value"])
        candidate = "\n".join(lines)
        require(ast.dump(module) == ast.dump(_parse(candidate)) and candidate != text, "scope_change")
        path = cite["path"]
        diff = difflib.unified_diff(text.splitlines(True), candidate.splitlines(True),
                                    "a/" + path, "b/" + path)
        return candidate.encode(), "".join(diff).encode()
    except (SyntaxError, RecursionError, OverflowError):
        raise ValueError("compile_error") from None
