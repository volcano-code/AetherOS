"""R5-05 public-only triage. No execution of user-supplied drivers or test commands."""

import ast
import json
import re
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import aetheros_causal_propose as engine
from aetheros.workbench import (
    evidence_search as search,
    causal_context,
    vector_index,
    execution_context,
)
from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint
from aetheros.history.snapshot import digest

VERSION = "R5-05.1"


def site(repo, i):
    c = repo.index[i][0]
    return [c["path"], c["symbol"], c["start"]]


def frames(repo, text):
    """Resolve Python and pytest frames against tracked functions only."""
    hits = []
    for line in text.splitlines()[-150:]:
        m = re.search(r'File "([^"]+\.py)", line (\d{1,8})(?:, in ([\w.]+))?', line)
        if not m:
            m = re.search(r"([^\s:]+\.py):(\d{1,8})(?:: in ([\w.]+))?", line)
        if not m:
            continue
        raw, n, name = m.groups()
        path = raw.replace(chr(92), "/")
        candidates = [
            i
            for i, (c, *_) in enumerate(repo.index)
            if (path == c["path"] or path.endswith("/" + c["path"]))
            and c["start"] <= int(n) <= c["end"]
            and (not name or name == c["symbol"].split(".")[-1])
        ]
        if len(candidates) == 1:
            hits.append((candidates[0], int(n)))
    return hits[-12:]


def chain(repo, edges, start):
    """Bounded caller and callee traversal, retaining direction and exact call sites."""
    seen = {start}
    result = []
    for depth in range(1, 4):
        more = set()
        for i, links in edges.items():
            for edge in links:
                j = edge["to"]
                if (i in seen) == (j in seen):
                    continue
                result.append(
                    dict(caller=site(repo, i), callee=site(repo, j), line=edge["line"], depth=depth)
                )
                more.update([i, j])
                if len(result) >= 24:
                    return result
        seen.update(more)
        if not more:
            break
    return result


def rank(repo, ticket, encoder, stack):
    query = ticket.issue
    profile = fingerprint(vector_index.profile())
    require(
        encoder["query"] == digest(query.encode())
        and encoder["profile"] == profile
        and encoder["documents"] == fingerprint(vector_index.documents(repo, profile)[0]),
        "different query or snapshot",
    )
    routes, edges = search.ranks(repo, query, encoder["cosines"])
    original = search.top(routes["full"]) + routes["full"]["order"]
    hints = frames(repo, stack)
    named = [
        i
        for i, (c, *_) in enumerate(repo.index)
        if len(c["symbol"]) >= 3 and search._named(query, c["symbol"])
    ]
    direct = list(
        dict.fromkeys(
            [i for i, _ in reversed(hints)]
            + (named if ticket.adapter == "return ENTRY(*x)" else [])
        )
    )
    linked = [e["to"] for i in direct for e in edges.get(i, [])]
    order = list(dict.fromkeys(direct + original + linked))
    skips = Counter()
    possible = []
    for i in order:
        c = repo.index[i][0]
        try:
            fn = ast.parse(search.coedit.source(repo, c)).body[0]
            reason = search._callable(repo, c, fn, ticket)
        except (SyntaxError, ValueError, RecursionError):
            reason = "unsupported"
        if reason:
            skips[reason] += 1
        else:
            possible.append(i)
    # Preserve hybrid leaders, then reserve slots for evidence from actual callers.
    preferred = [i for i in possible if i in direct]
    lead = list(
        dict.fromkeys(
            preferred + possible[:5] + [i for i in possible if i in linked][:2] + possible
        )
    )
    return lead[:8], edges, hints, dict(skips)


def locate(repo, ticket, encoder, stack=""):
    ranked, edges, hints, skips = rank(repo, ticket, encoder, stack)

    def trace(program, driver, inputs):
        return causal_context.resolve(repo, program).trace(program, driver, inputs)

    point = search.inspect(repo, ticket, search._route(ranked, ranked), edges, trace)
    out = dict(
        version=VERSION,
        status="ambiguous" if point["ambiguous"] else "not_reproduced",
        frames=[site(repo, i) + [n] for i, n in hints],
        filtered=skips,
        top=[site(repo, i) for i in ranked],
        probes=[],
        confirmed=None,
        chain=[],
    )
    for i, hit in zip(ranked, point["probes"]):
        out["probes"].append(hit.get("skip") or hit.get("reject") or "matched")
    if point["choice"] is None:
        if hints:
            out["chain"] = chain(repo, edges, hints[-1][0])
        return out
    k = point["choice"]
    hit = point["probes"][k]
    again = search._probe(repo, ticket, edges, ranked[k], trace)
    if not again.get("matched") or fingerprint(hit["observations"]) != fingerprint(
        again["observations"]
    ):
        out["status"] = "unstable"
        return out
    # Line offsets in the isolated program are relative to the two source excerpts.
    observed = {line for row in again["observations"] for line, *_ in row["events"]}
    cursor = 1
    out["executed"] = []
    for cite in hit["sites"].values():
        size = cite["end"] - cite["start"] + 1
        lines = sorted(
            cite["start"] + line - cursor for line in observed if cursor <= line < cursor + size
        )
        if lines:
            out["executed"].append(dict(path=cite["path"], symbol=cite["symbol"], lines=lines))
        cursor += size
    out.update(
        status="located",
        confirmed=site(repo, ranked[k]),
        chain=chain(repo, edges, ranked[k]),
        observations=fingerprint(again["observations"]),
    )
    return out


def literal(text):
    try:
        return json.loads(text)
    except ValueError:
        return ast.literal_eval(text)


def bind_call(repo, call, name):
    """Convert unambiguous literal keyword arguments to an equivalent positional prefix."""
    args = [ast.literal_eval(a) for a in call.args]
    if not call.keywords:
        return args
    (cite,) = [c for c, *_ in repo.index if c["symbol"] == name]
    fn = ast.parse(search.coedit.source(repo, cite)).body[0]
    params = fn.args
    names = [a.arg for a in params.posonlyargs + params.args]
    supplied = {kw.arg: ast.literal_eval(kw.value) for kw in call.keywords}
    require(
        len(supplied) == len(call.keywords)
        and set(supplied) <= set(names[max(len(args), len(params.posonlyargs)) :]),
        "unsupported keywords",
    )
    while supplied:
        i = len(args)
        if names[i] in supplied:
            args.append(supplied.pop(names[i]))
        else:
            offset = i - len(names) + len(params.defaults)
            require(offset >= 0, "missing parameter")
            value = ast.literal_eval(params.defaults[offset])
            require(type(value) in (str, int, bool, float, type(None)), "unsafe default")
            args.append(value)
    return args


def sentence(repo, text):
    """Parse only reported literal observations, without evaluating calls."""
    match = re.search(
        r"([A-Za-z_]\w*\([^\n]{0,320}?\))\s*(?:实际)?(?:返回|输出|得到|returns?|produces?)\s*(.{1,240}?)\s*(?:[,，;；]\s*)?(?:预期(?:返回|为)?|应该(?:返回|为)?|instead of|expected)\s*(.{1,240})",
        text,
        re.I,
    )
    if match:
        try:
            call = ast.parse(match[1], mode="eval").body
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name):
                name = call.func.id
                return name, [
                    dict(
                        args=bind_call(repo, call, name),
                        actual=literal(match[2].strip()),
                        expected=literal(match[3].strip().removesuffix("。").removesuffix(".")),
                    )
                ]
        except (TypeError, ValueError, SyntaxError, RecursionError):
            pass
    return None, []


def fixture_assertion(tree, test):
    """Use only fixture functions whose entire body returns one literal."""
    values = {}
    names = {a.arg for a in test.args.args}
    for fn in tree.body:
        if (
            isinstance(fn, ast.FunctionDef)
            and fn.name in names
            and len(fn.body) == 1
            and isinstance(fn.body[0], ast.Return)
            and len(fn.decorator_list) == 1
            and ast.unparse(fn.decorator_list[0])
            in ("pytest.fixture", "fixture", "pytest.fixture()", "fixture()")
        ):
            values[fn.name] = fn.body[0].value

    class Resolve(ast.NodeTransformer):
        def visit_Name(self, node):
            return values.get(node.id, node)

    return ast.unparse(Resolve().visit(test.body[0]))


def assertion(text, repo=None):
    """Extract only an equality to a literal. Never evaluate a function call."""
    for line in text.splitlines():
        line = line.strip().removeprefix(">").strip()
        if not line.startswith("assert "):
            continue
        try:
            (stmt,) = ast.parse(line).body
            cmp = stmt.test
            if (
                not isinstance(cmp, ast.Compare)
                or len(cmp.ops) != 1
                or not isinstance(cmp.ops[0], ast.Eq)
            ):
                continue
            call = cmp.left
            if not isinstance(call, ast.Call) or not isinstance(
                call.func, (ast.Name, ast.Attribute)
            ):
                continue
            name = call.func.id if isinstance(call.func, ast.Name) else call.func.attr
            args = bind_call(repo, call, name)
            expected = ast.literal_eval(cmp.comparators[0])
            if json.loads(json.dumps([args, expected], allow_nan=False)) != [args, expected]:
                continue
            return name, [dict(args=args, expected=expected)]
        except (SyntaxError, ValueError, AttributeError, TypeError, RecursionError):
            continue
    return None, []


def intake(repo, data):
    require(
        isinstance(data, dict) and set(data) <= {"issue", "examples", "traceback", "pytest"},
        "invalid issue fields",
    )
    raw = data["issue"]
    stack = data.get("traceback", "")
    require(
        isinstance(raw, str) and isinstance(stack, str) and len(stack) + len(raw) <= 32000,
        "invalid issue",
    )
    body = raw.split("Traceback (most recent call last)")[0]
    text = " ".join(body.split())
    issue = engine.auto_jobs.issue_text(text or "Reproduce reported Python traceback")
    stack = raw + "\n" + stack
    rows = data.get("examples", [])
    name = None
    if not rows:
        name, rows = assertion(raw, repo)
        if not rows:
            name, rows = sentence(repo, body)
        if not rows and data.get("pytest"):
            path, sep, fn = data["pytest"].partition("::")
            require(path in repo.tests and sep and fn.isidentifier(), "unknown test")
            tree = ast.parse(repo.files[path])
            for test in tree.body:
                if isinstance(test, ast.FunctionDef) and test.name == fn:
                    assertions = [s for s in test.body if isinstance(s, ast.Assert)]
                    if len(assertions) == len(test.body) == 1:
                        name, rows = assertion(fixture_assertion(tree, test), repo)
    if not rows:
        fields = {}
        for line in body.splitlines():
            m = re.fullmatch(
                r"\s*(输入|参数|实际|预期|args|actual|expected|actual_error|expected_error)\s*[:：]\s*(.+)",
                line,
                re.I,
            )
            if m:
                key = {"输入": "args", "参数": "args", "实际": "actual", "预期": "expected"}.get(
                    m[1], m[1].lower()
                )
                require(key not in fields, "duplicate field")
                fields[key] = literal(m[2])
        if "args" in fields:
            rows = [fields]
    hints = frames(repo, stack)
    result = dict(
        version=VERSION,
        status="needs_input",
        frames=[site(repo, i) + [n] for i, n in hints],
        chain=[],
        confirmed=None,
    )
    if hints:
        result["chain"] = chain(repo, search.call_search.graph(repo), hints[-1][0])
    errors = re.findall(r"(?m)^([A-Za-z_]\w*(?:Error|Exception))(?::|$)", stack)
    if errors:
        result["exception"] = errors[-1]
    if not rows or not all("expected" in r or "expected_error" in r for r in rows):
        result["question"] = "请提供一组能重现错误的位置参数和预期返回值或异常类型。"
        return result, None
    if len(rows) == 1 and errors and not ("actual" in rows[0] or "actual_error" in rows[0]):
        rows = [dict(rows[0], actual_error=errors[-1])]
    if not all("actual" in r or "actual_error" in r for r in rows):
        # Do not invent a cause from a plausible exception. Only infer actuals on
        # a single explicitly referenced function, using the isolated runner.
        choices = [i for i, (c, *_) in enumerate(repo.index) if name and c["symbol"] == name]
        if not name and hints:
            choices = [hints[-1][0]]
        if len(choices) != 1 or any("actual" in r or "actual_error" in r for r in rows):
            result["question"] = "请补充原版本的实际返回值或异常类型。"
            return result, None
        t = engine._ordinary(issue, rows)
        i = choices[0]
        hit = execution_context.options(repo, search.call_search.graph(repo), i)
        program = execution_context.bundle(repo, hit, {})
        observed = causal_context.resolve(repo, program).trace(
            program, t.driver(hit["sites"]["A"]), t.inputs
        )
        if not observed:
            result["question"] = "未能执行公开断言，请补充原版本的实际输出。"
            return result, None
        rows = [
            dict(r, **{"actual_error" if o["value"][0] == "error" else "actual": o["value"][1]})
            for r, o in zip(rows, observed, strict=True)
        ]
    if all(
        (
            "actual" in r
            and "expected" in r
            and fingerprint(r["actual"]) == fingerprint(r["expected"])
        )
        or ("actual_error" in r and r.get("expected_error") == r["actual_error"])
        for r in rows
    ):
        result.update(status="not_reproduced", question="公开样例已满足预期，请提供失败输入。")
        return result, None
    if name and not search._named(issue, name):
        issue = name + " " + issue
    ticket = engine.parse(dict(issue=issue, examples=rows))
    return result, ticket


def diagnose(source, data):
    require("::" in source, "pin a full revision")
    repo = engine.Repository.open(source)
    info, ticket = intake(repo, data)
    if not ticket:
        return info, None
    encoder = vector_index.VectorIndex().score(repo, ticket.issue)
    result = locate(repo, ticket, encoder, data["issue"] + "\n" + data.get("traceback", ""))
    result["query"] = encoder["query"]
    if "exception" in info:
        result["exception"] = info["exception"]
    if not result["confirmed"]:
        result["question"] = "请提供另一组能区分候选函数的输入及实际、预期结果。"
        return result, None
    path, symbol, _ = result["confirmed"]
    issue = (path + " " + symbol + " " + ticket.issue).encode()[:1200].decode(errors="ignore")
    examples = [
        {
            "args": args,
            "actual_error" if a[0] == "error" else "actual": a[1],
            "expected_error" if e[0] == "error" else "expected": e[1],
        }
        for args, a, e in zip(ticket.inputs, ticket.actual, ticket.expected, strict=True)
    ]
    return result, dict(issue=issue, examples=examples)
