"""Infer missing parent observations from issue examples, then recheck the selected site."""

import ast
import json
import re

from aetheros.approvals.models import ApprovalError
from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint
from scripts import aetheros_issue as issue

VERSION = "R5-10.1"

# The left-hand side is a call to a single identifier or an argument list.
# Treat issue text strictly as data. No user expression is sent to the executor.
EXAMPLE = re.compile(
    r"^(?:[-*]\s+)?(?:调用\s*|输入\s*[:：]?\s*)?([A-Za-z_]\w*\(.*\)|\[.*\])"
    r"\s*(?:->|=>|→|should return\s+|应(?:当|该)?返回|预期(?:为)?[:：]?|"
    r"should\s+(?=raise\s)|应(?:当|该)?(?=抛出))\s*(.+)$",
    re.I,
)
RAISES = re.compile(r"(?:raises?\s+|抛出\s*)([A-Za-z_]\w{0,63})", re.I)


def extract(repo, text):
    """Collect all reported examples, including controls. Never silently mix targets."""
    rows = []
    target = None
    for line in text.splitlines():
        line = line.strip().strip("`").strip()
        match = EXAMPLE.fullmatch(line)
        if not match:
            require(not re.search(r"(?:\)|\])\s*(?:->|=>|→)", line), "malformed example")
            continue
        require(len(rows) < 8, "too many examples")
        expr, expected = match.groups()
        name = None
        if expr.startswith("["):
            args = issue.literal(expr)
        else:
            call = ast.parse(expr, mode="eval").body
            require(
                isinstance(call, ast.Call) and isinstance(call.func, ast.Name), "literal call only"
            )
            name = call.func.id
            args = issue.bind_call(repo, call, name)
        require(not rows or name == target, "mixed targets")
        target = name
        expected = expected.strip().removesuffix("。").removesuffix(".")
        error = RAISES.fullmatch(expected)
        row = dict(args=args)
        if error:
            row["expected_error"] = error[1]
        else:
            row["expected"] = issue.literal(expected)
        require(json.loads(json.dumps(row, allow_nan=False)) == row, "JSON data only")
        rows.append(row)
    return target, rows


def refuse(question, status="needs_input"):
    return dict(version=VERSION, status=status, confirmed=None, question=question), None


def choose(repo, ticket, name, ranked, edges, hints):
    """Missing actuals are inferred only from named or corroborated entry points."""

    def trace(program, driver, inputs):
        return issue.causal_context.resolve(repo, program).trace(program, driver, inputs)

    if name:
        pinned = [i for i, (c, *_) in enumerate(repo.index) if c["symbol"] == name]
    elif hints:
        pinned = [hints[-1][0]]
    else:
        pinned = []
    matches = []
    for i in ranked:
        if pinned and i not in pinned:
            continue
        hit = issue.search._probe(repo, ticket, edges, i, trace)
        obs = hit.get("observations")
        if not obs:
            continue
        if hit.get("reject") == "no_failure":
            # An unnamed search also finding a fully correct function is ambiguous.
            if pinned:
                return "not_reproduced", None
            return "ambiguous", None
        values = [r["value"] for r in obs]
        if any(
            v[0] == "error"
            and (not r.get("frames") or v[1] in ("NameError", "ImportError", "ModuleNotFoundError"))
            for v, r in zip(values, obs)
        ):
            continue
        if not pinned:
            # A random wrong answer or a type error is not localization evidence.
            if (
                not any(
                    v[0] == "value" and v[1] is not None and fingerprint(v) == fingerprint(e)
                    for v, e in zip(values, ticket.expected)
                )
                or not hit.get("matched")
                or len(set(map(fingerprint, values))) < 2
            ):
                continue
        matches.append((i, obs))
    if len(matches) != 1:
        return ("ambiguous" if matches else "not_reproduced"), None
    return "located", matches[0]


def diagnose(source, data):
    """Extend legacy triage for multi-example reports without an observed output."""
    require("::" in source, "pin a full revision")
    if not isinstance(data, dict) or set(data) - {"issue", "examples", "traceback"}:
        return issue.diagnose(source, data)
    raw, stack = data.get("issue"), data.get("traceback", "")
    require(
        isinstance(raw, str) and isinstance(stack, str) and len(raw) + len(stack) <= 32000,
        "invalid issue",
    )
    body = raw.split("Traceback (most recent call last)")[0]
    rows = data.get("examples", [])
    if rows:
        if (
            not isinstance(rows, list)
            or len(rows) < 2
            or stack
            or any(not isinstance(r, dict) or "actual" in r or "actual_error" in r for r in rows)
        ):
            return issue.diagnose(source, data)
    elif not any(EXAMPLE.fullmatch(line.strip().strip("`").strip()) for line in body.splitlines()):
        return issue.diagnose(source, data)
    repo = issue.engine.Repository.open(source)
    name = None
    try:
        text = issue.engine.auto_jobs.issue_text(" ".join(body.split()))
        if not rows:
            name, rows = extract(repo, body)
        ticket = issue.engine._ordinary(text, rows)
    except (ValueError, TypeError, SyntaxError, RecursionError, ApprovalError):
        return refuse("请使用同一函数、互不重复的 JSON 参数和预期返回值，最多八组。")
    stack = raw + "\n" + stack
    if name and sum(c["symbol"] == name for c, *_ in repo.index) != 1:
        return refuse("未找到唯一的同名函数，请补充调用位置或堆栈。", "ambiguous")
    if not name and len(rows) < 2 and not issue.frames(repo, stack):
        return refuse("请补充一个已知正确的对照样例或指明调用的函数名。")
    encoder = issue.vector_index.VectorIndex().score(repo, text)
    ranked, edges, hints, _ = issue.rank(repo, ticket, encoder, stack)
    status, choice = choose(repo, ticket, name, ranked, edges, hints)
    if choice is None:
        return refuse("无法唯一复现，请补充函数名或一组明确的实际输出。", status)
    i, observations = choice
    examples = [
        dict(row, **{"actual" if obs["value"][0] == "value" else "actual_error": obs["value"][1]})
        for row, obs in zip(rows, observations, strict=True)
    ]
    try:
        observed = issue.engine.parse(dict(issue=text, examples=examples))
    except (ValueError, TypeError, RecursionError, ApprovalError):
        return refuse("实际输出超出样例范围，请提供更小的复现输入。")
    result = issue.locate(repo, observed, encoder, stack)
    if result["confirmed"] != issue.site(repo, i) or result.get("observations") != fingerprint(
        observations
    ):
        return refuse("复验时执行位置或轨迹不一致，请提供稳定的复现步骤。", "unstable")
    result.update(version=VERSION, query=encoder["query"], inferred=len(examples))
    path, symbol, _ = result["confirmed"]
    query = (path + " " + symbol + " " + text).encode()[:1200].decode(errors="ignore")
    return result, dict(issue=query, examples=examples)
