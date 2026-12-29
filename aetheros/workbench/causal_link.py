"""Check the incoming edge to an already validated numeric-default edit.

This makes two more *experiments*, never a public pass. No expression supplied
by the repository is evaluated here. Only a literal one-byte insertion in the
unique directly connected, anchored verbose pattern is supported.
"""

import ast
from copy import deepcopy
from dataclasses import dataclass
import re

from aetheros.history.admission import require


@dataclass(frozen=True)
class Link:
    helper: str
    caller: str
    group: str
    line: int
    caller_only: str
    both: str


def _one(nodes):
    values = list(nodes)
    require(len(values) == 1, "missing or ambiguous source")
    return values[0]


def _helper(module, current):
    """Check both changes against the original syntax tree, including the else operand."""
    require(len(module.body) == len(current.body), "changed module")
    fn = _one(a for a, b in zip(module.body, current.body) if ast.dump(a) != ast.dump(b))
    require(
        isinstance(fn, ast.FunctionDef)
        and not fn.decorator_list
        and not fn.args.posonlyargs
        and len(fn.args.args) == 2
        and len(fn.body) == 1,
        "not a supported helper",
    )
    require(
        _one(
            n
            for n in ast.walk(module)
            if getattr(n, "name", None) == fn.name or isinstance(n, ast.arg) and n.arg == fn.name
        )
        is fn,
        "shadowed helper",
    )
    label, number = (a.arg for a in fn.args.args)
    gate = fn.body[0]
    require(
        isinstance(gate, ast.If)
        and not gate.orelse
        and isinstance(gate.body[-1], ast.Return)
        and ast.unparse(gate.test) == f"{label} and {number}",
        "unexpected guard",
    )
    conversion = _one(n for n in ast.walk(gate.body[-1]) if isinstance(n, ast.Call))
    require(ast.unparse(conversion) == f"int({number})", "not a decimal conversion")
    new_arg = ast.parse(f"0 if {number} is None else {number}", mode="eval").body
    expected = deepcopy(
        module, {id(gate.test): gate.test.values[0], id(conversion.args[0]): new_arg}
    )
    require(ast.dump(expected) == ast.dump(current), "unexpected helper edit")
    return fn


def _caller(tree, fn):
    cls, caller, call = _one(
        (c, f, x)
        for c in tree.body
        if isinstance(c, ast.ClassDef)
        for f in c.body
        if isinstance(f, ast.FunctionDef) and f.name == "__init__"
        for x in ast.walk(f)
        if isinstance(x, ast.Call) and isinstance(x.func, ast.Name) and x.func.id == fn.name
    )
    require(
        _one(n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == fn.name) is call.func
        and len(call.args) == 2
        and not call.keywords
        and len(caller.body) >= 3
        and len(caller.args.args) == 2
        and not caller.decorator_list
        and not cls.decorator_list,
        "indirect helper use",
    )
    obj, text = (a.arg for a in caller.args.args)
    binding, check = caller.body[:2]
    require(
        isinstance(binding, ast.Assign)
        and len(binding.targets) == 1
        and isinstance(binding.targets[0], ast.Name)
        and isinstance(binding.value, ast.Call)
        and isinstance(binding.value.func, ast.Attribute)
        and isinstance(binding.value.func.value, ast.Attribute),
        "missing matcher",
    )
    var = binding.targets[0].id
    field = binding.value.func.value.attr
    require(
        ast.unparse(binding.value) == f"{obj}.{field}.search({text})"
        and isinstance(check, ast.If)
        and ast.unparse(check.test) == f"not {var}"
        and not check.orelse
        and len(check.body) == 1
        and isinstance(check.body[0], ast.Raise)
        and call.lineno > check.end_lineno,
        "unconfirmed input edge",
    )
    groups = [
        n
        for n in ast.walk(caller)
        if isinstance(n, ast.Call) and ast.unparse(n.func) == f"{var}.group"
    ]
    allowed = {binding.targets[0], check.test.operand, *(g.func.value for g in groups)}
    require(
        all(n in allowed for n in ast.walk(caller) if isinstance(n, ast.Name) and n.id == var),
        "reassigned matcher",
    )
    for arg in groups:
        require(
            not arg.keywords
            and len(arg.args) == 1
            and isinstance(arg.args[0], ast.Constant)
            and type(arg.args[0].value) is str
            and arg.args[0].value.isidentifier(),
            "indirect capture",
        )
    require(all(arg in groups for arg in call.args), "unlinked arguments")
    keys = [x.args[0].value for x in call.args]
    require(
        keys[0] != keys[1] and all(sum(g.args[0].value == k for g in groups) == 1 for k in keys),
        "aliased capture",
    )
    return cls, caller, field, keys


def _pattern(tree, cls, field):
    require(
        sum(isinstance(n, ast.alias) and (n.asname or n.name) == "re" for n in ast.walk(tree)) == 1
        and any(isinstance(n, ast.Import) and ast.unparse(n) == "import re" for n in tree.body)
        and not any(
            isinstance(n, ast.Name) and n.id == "re" and not isinstance(n.ctx, ast.Load)
            for n in ast.walk(tree)
        ),
        "unknown compiler",
    )
    require(
        sum(isinstance(n, ast.Attribute) and n.attr == field for n in ast.walk(cls)) == 1,
        "shared matcher",
    )
    target = _one(
        n
        for n in ast.walk(cls)
        if isinstance(n, ast.Name) and n.id == field and isinstance(n.ctx, ast.Store)
    )
    item = _one(n for n in cls.body if isinstance(n, ast.Assign) and n.targets == [target])
    call = item.value
    require(
        isinstance(call, ast.Call)
        and ast.unparse(call.func) == "re.compile"
        and len(call.args) == 2
        and not call.keywords
        and ast.unparse(call.args[1]) == "re.VERBOSE"
        and isinstance(call.args[0], ast.Constant)
        and isinstance(call.args[0].value, str),
        "unknown parser",
    )
    return call.args[0]


def follow(original: str, validated: str) -> Link:
    """Follow a prevalidated two-site change. Reject unresolved or shared captures."""
    tree = ast.parse(original)
    current = ast.parse(validated)
    fn = _helper(tree, current)
    left, right = original.splitlines(keepends=True), validated.splitlines(keepends=True)
    require(
        len(left) == len(right)
        and left[: fn.lineno - 1] == right[: fn.lineno - 1]
        and left[fn.end_lineno :] == right[fn.end_lineno :],
        "outside helper",
    )
    cls, caller, field, (label, number) = _caller(tree, fn)
    pattern = _pattern(tree, cls, field)
    tag = f"(?P<{label}>"
    digits = f"(?P<{number}>[0-9]+)"
    rows = [s.partition("#")[0].strip() for s in pattern.value.splitlines()]
    i = _one(i for i, row in enumerate(rows) if row == digits)
    require(
        i >= 3
        and i + 1 < len(rows)
        and rows[i + 1] == ")?"
        and re.fullmatch(r"\(\?P<\w+>", rows[i - 2])
        and re.fullmatch(re.escape(tag) + r"\([a-zA-Z]+(?:\|[a-zA-Z]+)*\)\)", rows[i - 1])
        and pattern.value.strip().startswith("^")
        and pattern.value.strip().endswith("$")
        and original.count(digits) == validated.count(digits) == 1,
        "not a required decimal suffix",
    )
    line = pattern.lineno + i
    require(digits in left[line - 1], "unstable line mapping")

    def change(code, source):
        changed = code.replace(digits, digits + "?")
        anchor = _one(
            n for n in ast.walk(source) if isinstance(n, ast.Constant) and n.value == pattern.value
        )
        wanted = ast.Constant(value=pattern.value.replace(digits, digits + "?"), kind=anchor.kind)
        expected = deepcopy(source, {id(anchor): wanted})
        require(ast.dump(expected) == ast.dump(ast.parse(changed)), "unexpected caller edit")
        return changed

    return Link(
        fn.name,
        cls.name + "." + caller.name,
        number,
        line,
        change(original, tree),
        change(validated, current),
    )
