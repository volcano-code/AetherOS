"""R5-02. Strict model envelopes and small, auditable syntactic normalizations.

No completion of missing identifiers, arguments, operators or truncated model turns.
The default renderer remains the frozen R5-01 editor.
"""

import ast
from copy import deepcopy
from difflib import unified_diff
from io import StringIO
import re
from textwrap import dedent, indent
import tokenize

from aetheros.history.ten_model import validate as validate_schema
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from . import atomic_edit as editor, focus_edit, edit_policy
from .edit_policy import EditError, check
from . import reliable_operand

CONTAMINATION = re.compile(
    r"<\||\|>|</?think>|/(?:no_)?think\b|(?:^|\n)\s*(?:human|assistant|system|user)\s*:", re.I
)
FENCE = re.compile(r"```(\w*)[ \t]*\n(.*?)\n```", re.S)
BLOCK = re.compile(r"^(if|for|while|with|except|try|match|async for|async with)\b")


def _unwrap(value, languages, layer):
    value = value.strip()
    if "```" not in value:
        return value, False
    match = FENCE.fullmatch(value)
    check(match and match[1].lower() in languages and "```" not in match[2], layer, "mixed_output")
    return match[2], True


def envelope(schema, turn):
    check(turn["finish"] == "stop", "response", "output_truncated")
    text = turn["response"]
    check(type(text) is str and 0 < len(text) <= 32768, "response", "invalid_reply")
    raw, fenced = _unwrap(text, ("", "json"), "response")
    try:
        data = parse_protocol_json(raw.encode())
        validate_schema(schema, data)
    except (ValueError, TypeError, OverflowError, RecursionError) as exc:
        raise EditError("response", "invalid_reply") from exc

    def clean(item):
        if isinstance(item, dict):
            for part in item.values():
                clean(part)
        elif isinstance(item, str):
            check(not CONTAMINATION.search(item), "response", "mixed_output")

    clean(data)
    return data, ["json_fence"] if fenced else []


def _closer(text):
    pairs = {"(": ")", "[": "]", "{": "}"}
    stack = []
    try:
        for tok in tokenize.generate_tokens(StringIO(text).readline):
            if tok.type in (tokenize.ERRORTOKEN, tokenize.COMMENT):
                return None
            if tok.type != tokenize.OP:
                continue
            if tok.string in pairs:
                stack.append(pairs[tok.string])
            elif tok.string in pairs.values() and (not stack or stack.pop() != tok.string):
                return None
    except tokenize.TokenError as exc:
        if len(stack) == 1 and "multi-line statement" in str(exc):
            return stack[0]
    except (SyntaxError, ValueError):
        pass
    return None


def _parse(text):
    return ast.parse(text + "\n    pass" if text.endswith(":") and BLOCK.match(text) else text)


def _balanced(text, source, repairs):
    try:
        _parse(text)
        return text
    except SyntaxError:
        pass
    # The JSON layer may consume one slash in a Python string. Recover only a
    # standalone one-character literal already spelled that way in the parent.
    for quote in ("'", '"'):
        wrong = quote + "\\" + quote
        correct = quote + "\\\\" + quote
        if any(q + "\\\\" + q in source for q in ("'", '"')) and text.count(wrong) == 1:
            candidate = text.replace(wrong, correct)
            try:
                _parse(candidate)
            except SyntaxError:
                continue
            repairs.append("literal_escape")
            return candidate
    if "\n" not in text:
        closer = _closer(text)
        if closer:
            _parse(text + closer)
            repairs.append("closing_delimiter")
            return text + closer
    raise EditError("syntax", "compile_error")


def _statement(source, line):
    spans = editor.anchors(source)
    check(line in spans, "scope", "invalid_anchor")
    start, end = spans[line]
    return next(
        n
        for n in ast.walk(editor.function(source))
        if isinstance(n, ast.stmt) and n.lineno == start and n.end_lineno == end
    )


def _trivial(test):
    # A conservative exclusion criterion, not a Python equivalence checker.
    return (
        isinstance(test, (ast.Constant, ast.Lambda))
        or isinstance(test, (ast.List, ast.Tuple, ast.Set))
        and not any(isinstance(v, ast.Starred) for v in test.elts)
        or isinstance(test, ast.Dict)
        and None not in test.keys
    ) or (
        isinstance(test, ast.Compare)
        and len(test.ops) == 1
        and isinstance(test.ops[0], (ast.Eq, ast.NotEq, ast.Is, ast.IsNot))
        and ast.dump(test.left) == ast.dump(test.comparators[0])
    )


def _guard(at, stmt, source, reply):
    repairs = []
    condition = reply["when"].strip()
    value = reply["value"].strip()
    if condition.startswith("if "):
        condition = condition[3:].removesuffix(":").strip()
        repairs.append("guard_header")
    if value.startswith("if ") and "\n" not in value:
        inline = ast.parse(value).body
        check(
            len(inline) == 1
            and isinstance(inline[0], ast.If)
            and ast.dump(inline[0].test) == ast.dump(ast.parse(condition, mode="eval").body)
            and not inline[0].orelse
            and len(inline[0].body) == 1
            and isinstance(inline[0].body[0], ast.Return)
            and inline[0].body[0].value is not None,
            "scope",
            "guard_drift",
        )
        value = ast.get_source_segment(value, inline[0].body[0].value)
        repairs.append("guard_inline")
    if value.startswith("return "):
        value = value[7:].strip()
        repairs.append("guard_return")
    for field in (condition, value):
        check(
            field and not any(c in field for c in "\r\n\t\0") and not CONTAMINATION.search(field),
            "syntax",
            "invalid_text",
        )
    condition = _balanced(condition, source, repairs)
    value = _balanced(value, source, repairs)
    test = ast.parse(condition, mode="eval").body
    expr = ast.parse(value, mode="eval").body
    check(
        not _trivial(test)
        and any(isinstance(n, (ast.Name, ast.Attribute)) for n in ast.walk(test)),
        "policy",
        "constant_guard",
    )
    if isinstance(stmt, ast.Return) and stmt.value:
        check(ast.dump(stmt.value) != ast.dump(expr), "policy", "ineffective")
    if isinstance(stmt, ast.If):
        check(
            ast.dump(stmt.test) != ast.dump(test)
            or len(stmt.body) != 1
            or not isinstance(stmt.body[0], ast.Return)
            or stmt.body[0].value is None
            or ast.dump(stmt.body[0].value) != ast.dump(expr),
            "policy",
            "ineffective",
        )
    check(
        not any(
            isinstance(n, (ast.Yield, ast.YieldFrom)) for n in ast.walk(editor.function(source))
        ),
        "policy",
        "generator_guard",
    )
    new = f"if {condition}:\n    return {value}"
    # Parentheses, comments or a colon must never turn expressions into statements.
    check(
        ast.dump(ast.parse(new))
        == ast.dump(
            ast.Module(
                body=[ast.If(test=test, body=[ast.Return(value=expr)], orelse=[])], type_ignores=[]
            )
        ),
        "scope",
        "guard_drift",
    )
    return dict(at=at, op="before", new=new), repairs


def normalize(sources, reply):
    if set(reply) == {"at", "instead"}:
        return reliable_operand.replace(sources, reply)
    at = reply["at"]
    tag, sep, line = at.partition(":")
    check(sep and tag in sources, "scope", "invalid_anchor")
    source = sources[tag]
    stmt = _statement(source, line)
    if set(reply) == {"at", "expression"}:
        changes = focus_edit.decode(focus_edit.catalog(sources), reply)
        return changes[0], []
    if set(reply) == {"at", "when", "value"}:
        return _guard(at, stmt, source, reply)
    check(set(reply) == {"at", "python"}, "response", "invalid_reply")
    raw = reply["python"]
    check(len(raw.encode()) <= 4096 and not CONTAMINATION.search(raw), "response", "mixed_output")
    body, fenced = _unwrap(raw, ("", "py", "python"), "syntax")
    repairs = ["python_fence"] if fenced else []
    text = dedent(body.strip("\n")).strip()
    mark = re.match(r"^([ABCD]:\d+)\*?\s*\|\s*", text)
    if mark:
        check(mark[1] == at, "scope", "label_mismatch")
        text = text[mark.end() :]
        repairs.append("line_label")
    check(text and not any(c in text for c in "\t\r\x00"), "syntax", "invalid_text")
    oldline = source.split("\n")[stmt.lineno - 1].strip()
    header = BLOCK.match(oldline)
    if header and "\n" not in text and text.startswith(header[0] + " ") and not text.endswith(":"):
        try:
            _parse(text + ":")
        except SyntaxError:
            pass
        else:
            text += ":"
            repairs.append("header_colon")
    text = _balanced(text, source, repairs)
    tree = _parse(text)
    check(tree.body, "syntax", "invalid_text")
    if (
        len(tree.body) == 1
        and isinstance(tree.body[0], ast.Expr)
        and not isinstance(tree.body[0].value, (ast.Yield, ast.YieldFrom, ast.Await))
    ):
        if isinstance(stmt, ast.Return):
            text = "return " + text
        elif isinstance(stmt, ast.If):
            text = "if " + text + ":"
        elif (
            isinstance(stmt, ast.Assign)
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
        ):
            text = stmt.targets[0].id + " = " + text
        elif not isinstance(stmt, ast.Expr):
            raise EditError("scope", "statement_mismatch")
        else:
            return dict(at=at, op="replace", new=text), repairs
        repairs.append("statement_wrapper")
    op = "replace"
    if "\n" not in text and text.endswith(":"):
        check(header and text.startswith(header[0] + " "), "scope", "invalid_header")
        op = "header"
    check(not header or op == "header", "scope", "preserve_suite")
    return dict(at=at, op=op, new=text), repairs


def fields(module, owner):
    """Read-only name evidence from a unique class in the same parent module."""
    classes = [s for s in module.body if isinstance(s, ast.ClassDef) and s.name == owner]
    if len(classes) != 1:
        return []
    methods = set()
    names = set()
    for stmt in classes[0].body:
        if (
            isinstance(stmt, ast.Assign)
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
        ):
            if stmt.targets[0].id == "__slots__" and isinstance(stmt.value, (ast.List, ast.Tuple)):
                names.update(
                    v.value
                    for v in stmt.value.elts
                    if isinstance(v, ast.Constant)
                    and isinstance(v.value, str)
                    and v.value.isidentifier()
                )
        if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        methods.add(stmt.name)
        args = stmt.args.posonlyargs + stmt.args.args
        if not args or args[0].arg != "self":
            continue
        for node in ast.walk(stmt):
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "self"
            ):
                names.add(node.attr)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                methods.add(node.func.attr)
    return sorted(
        a for a in names - methods - edit_policy.IO - edit_policy.DYNAMIC if not a.startswith("_")
    )


def _validate_method(original, fn, module, owner):
    try:
        editor.validate(original, fn, module, owner)
        return
    except EditError as exc:
        if exc.code != "unknown_attribute":
            raise
    known = set(fields(module, owner)) - {
        n.attr for n in ast.walk(original) if isinstance(n, ast.Attribute)
    }
    new_reads = {n.attr for n in ast.walk(fn) if isinstance(n, ast.Attribute) and n.attr in known}
    args = original.args.posonlyargs + original.args.args
    check(args and args[0].arg == "self" and new_reads, "policy", "unknown_attribute")
    for node in ast.walk(fn):
        if isinstance(node, ast.Attribute) and node.attr in new_reads:
            check(
                isinstance(node.ctx, ast.Load)
                and isinstance(node.value, ast.Name)
                and node.value.id == "self",
                "policy",
                "unknown_attribute",
            )
        if isinstance(node, ast.Call):
            check(
                not any(
                    isinstance(n, ast.Attribute) and n.attr in new_reads
                    for n in ast.walk(node.func)
                ),
                "policy",
                "new_call",
            )
    # The frozen validator derives field visibility from the parent AST. Supply
    # matched read declarations in validation-only copies, never in executable code.
    left, right = deepcopy(original), deepcopy(fn)
    for tree in (left, right):
        tree.body.extend(
            ast.Expr(
                value=ast.Attribute(
                    value=ast.Name(id="self", ctx=ast.Load()), attr=name, ctx=ast.Load()
                )
            )
            for name in sorted(new_reads)
        )
    editor.validate(left, right, module, owner)


def _roundtrip(before, after, path, patch):
    """Verify the one-file method fallback at the line and byte level as well."""
    raw = before.splitlines(True)
    rows = patch.splitlines(True)
    check(rows[:2] == ["--- a/" + path + "\n", "+++ b/" + path + "\n"], "scope", "roundtrip")
    start = 0
    out = []
    i = 2
    while i < len(rows):
        header = editor.HUNK.fullmatch(rows[i].rstrip("\n"))
        check(header, "scope", "roundtrip")
        a, n, b, m = [int(v or 1) for v in header.groups()]
        offset = a - int(n > 0)
        check(start <= offset <= len(raw), "scope", "roundtrip")
        out.extend(raw[start:offset])
        start = offset
        check(len(out) == b - int(m > 0), "scope", "roundtrip")
        i += 1
        while n or m:
            check(i < len(rows) and rows[i][0] in " +-", "scope", "roundtrip")
            op, line = rows[i][0], rows[i][1:]
            if op != "+":
                check(n > 0 and start < len(raw) and raw[start] == line, "scope", "roundtrip")
                n -= 1
                start += 1
            if op != "-":
                check(m > 0, "scope", "roundtrip")
                out.append(line)
                m -= 1
            i += 1
    check("".join(out + raw[start:]) == after, "scope", "roundtrip")


def _method(repo, sites, edits):
    """Compare a method in module coordinates, keeping the original docstring's literal bytes."""
    check(len(edits) == 1, "scope", "module_drift")
    originals = editor.sources(repo, sites)
    code = editor._edits(originals, edits)
    ((label, text),) = code.items()
    site = sites[label]
    path = site["path"]
    before = repo.files[path].decode()
    raw = repo.excerpt(site)
    margin = raw[: len(raw) - len(raw.lstrip())]
    start, end = site["start"], site["end"]
    expected = editor.parse(before)
    old = next(
        f
        for f in ast.walk(expected)
        if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and f.lineno == start
    )
    check(
        margin
        and old.end_lineno == end
        and old.name == site["symbol"].split(".")[-1]
        and edits[0]["op"] != "rewrite",
        "scope",
        "module_drift",
    )
    documented = ast.get_docstring(old) is not None
    doc_lines = old.body[0].end_lineno - start + 1 if documented else 1
    body = indent(text, margin).split("\n")
    check(body[:doc_lines] == raw.split("\n")[:doc_lines], "scope", "module_drift")
    fn = editor.function(text)
    check(fn.end_lineno == len(body), "scope", "trailing_text")
    _validate_method(
        editor.function(originals[label]), fn, expected, site["symbol"].rpartition(".")[0]
    )
    old.body = [old.body[0], *fn.body[1:]] if documented else fn.body
    lines = before.split("\n")
    lines[start - 1 : end] = body
    after = "\n".join(lines)
    check(ast.dump(editor.parse(after)) == ast.dump(expected), "scope", "module_drift")
    patch = "".join(
        unified_diff(before.splitlines(True), after.splitlines(True), "a/" + path, "b/" + path)
    )
    check(0 < len(patch.encode()) <= editor.LIMIT, "scope", "diff_limit")
    _roundtrip(before, after, path, patch)
    return code, {path: after.encode()}, patch


def render(repo, sites, edits):
    try:
        output = editor.render(repo, sites, edits)
    except EditError as exc:
        if exc.code not in ("module_drift", "unknown_attribute"):
            raise
        if exc.code == "unknown_attribute" and not any("." in c["symbol"] for c in sites.values()):
            raise
        return _method(repo, sites, edits)
    check(editor.from_diff(repo, sites, output[2]) == output, "scope", "roundtrip")
    return output


class _Simplify(ast.NodeTransformer):
    """Conservative rejection key only. Never use a simplified tree as executable code."""

    def visit_IfExp(self, node):
        self.generic_visit(node)
        if isinstance(node.test, ast.Constant):
            return node.body if node.test.value else node.orelse
        if ast.dump(node.body) == ast.dump(node.orelse):
            return node.body
        return node

    def visit_Assign(self, node):
        self.generic_visit(node)
        if (
            len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Name)
            and node.targets[0].id == node.value.id
        ):
            return None
        return node

    def visit_Pass(self, node):
        return None


def _key(fn):
    return ast.dump(_Simplify().visit(deepcopy(fn)))


def build(repo, sites, sources, reply, *, prepared=None):
    try:
        change, repairs = prepared or normalize(sources, reply)
        label = change["at"].partition(":")[0]
        code, modules, patch = render(repo, sites, [change])
        old, new = editor.function(sources[label]), editor.function(code[label])
        check(_key(old) != _key(new), "policy", "ineffective")
        if change["op"] == "header":
            candidate = _parse(change["new"]).body[0]
            if isinstance(candidate, (ast.If, ast.While)):
                check(not _trivial(candidate.test), "policy", "constant_guard")
        if change["op"] == "replace":
            stmt = _statement(sources[label], change["at"].partition(":")[2])
            replacement = ast.parse(change["new"])
            nodes = replacement.body
            if isinstance(stmt, ast.Return):
                check(
                    nodes and isinstance(nodes[-1], (ast.Return, ast.Raise)),
                    "scope",
                    "missing_return",
                )
            check(
                not any(
                    isinstance(n, (ast.IfExp, ast.If)) and _trivial(n.test)
                    for n in ast.walk(replacement)
                ),
                "policy",
                "constant_guard",
            )
            check(
                not any(
                    isinstance(s, (ast.Return, ast.Raise, ast.Break, ast.Continue))
                    for s in nodes[:-1]
                ),
                "policy",
                "dead_tail",
            )
        return dict(edits=[change], repairs=repairs, code=code, modules=modules, diff=patch)
    except EditError:
        raise
    except (
        KeyError,
        TypeError,
        ValueError,
        IndexError,
        RecursionError,
        OverflowError,
        SyntaxError,
        StopIteration,
    ) as exc:
        raise EditError("syntax", "compile_error") from exc
