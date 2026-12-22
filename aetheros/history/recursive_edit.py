"""Post-study restriction for a two-name argument swap in an existing recursive call.

No suggested change is synthesized for the model. The whole candidate must be byte
identical to the parent except for one such swap, including whitespace and comments.
"""
import ast
import difflib

from . import pair_edit, patch_v2
from .admission import require


def render(source, citation, response):
    text, excerpt, offset = pair_edit._validate(source, citation)
    old, new = patch_v2._fields(response)
    pos, size, replacement = patch_v2._anchor(excerpt, old, new)
    start = offset + pos
    candidate = (text[:start] + replacement + text[start+size:]).encode()
    tree = ast.parse(text)
    name = citation["symbol"]
    functions = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name]
    require(len(functions) == 1, "expected a top-level function")
    fn, = functions
    require(fn.lineno == citation["function_start"] and fn.end_lineno >= citation["end"]
            and not fn.decorator_list and not name.startswith("__"), "wrong function")
    rest = ast.Module(body=[stmt for stmt in tree.body if stmt is not fn], type_ignores=[])
    require(name not in patch_v2._bindings(rest) and not any(isinstance(n, ast.alias)
            and n.name == "*" for n in ast.walk(rest)), "ambiguous function binding")
    scope = ast.Module(body=fn.body, type_ignores=[])
    require(name not in patch_v2._bindings(scope) and not any(
        isinstance(n, ast.arg) and n.arg == name for n in ast.walk(fn.args)), "shadowed function")
    require(not any(isinstance(n, (ast.Lambda, ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef,
                                    ast.comprehension, ast.Global, ast.Nonlocal, ast.Import, ast.ImportFrom))
                    for n in ast.walk(scope)), "nested or mutable binding")
    lines = source.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1]+len(line))
    for node in ast.walk(scope):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == name
                and len(node.args) == 2 and not node.keywords and all(isinstance(arg, ast.Name)
                for arg in node.args) and citation["start"] <= node.lineno <= node.end_lineno <= citation["end"]):
            continue
        a, b = node.args
        if a.id == b.id:
            continue
        i, j = offsets[a.lineno-1]+a.col_offset, offsets[a.end_lineno-1]+a.end_col_offset
        k, end = offsets[b.lineno-1]+b.col_offset, offsets[b.end_lineno-1]+b.end_col_offset
        if candidate == source[:i]+source[k:end]+source[j:k]+source[i:j]+source[end:]:
            compile(candidate, "<candidate>", "exec", dont_inherit=True)
            path = citation["path"]
            patch = difflib.unified_diff(text.splitlines(True), candidate.decode().splitlines(True),
                                         "a/"+path, "b/"+path)
            return candidate, "".join(patch).encode()
    raise ValueError("expected only a recursive argument swap")
