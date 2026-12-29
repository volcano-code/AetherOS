"""Bounded public prefixes for iterator previews, separate from all frozen trials.

A string mode and a finite quota sometimes share an argument. If the same
exception moves from a rejecting guard to the dispatch loop, check the two
comparisons as a single rule intervention. This is not a general loop editor.
"""

import ast
from dataclasses import replace
import json

from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint
from aetheros.history.fourteen_score import same
from . import (
    atomic_edit as atomic,
    auto_jobs,
    causal_progress,
    causal_search as search,
    delivery_bundle,
    reliable_edit,
)

VERSION = "bounded-prefix.v2"
MAX_TAKE = 16
# The execution harness serializes rows as Python source. Decode a fresh JSON
# value at the call boundary so string interning cannot mask identity errors.
PREFIX = """from itertools import islice
from json import dumps, loads
args = loads(dumps(x[:-1], allow_nan=False))
return list(islice(ENTRY(*args), x[-1]))"""


def parse(issue, examples):
    rows = []
    for row in examples:
        require(
            type(row) is dict
            and type(row.get("args")) is list
            and type(row.get("take")) is int
            and 1 <= row["take"] <= MAX_TAKE,
            "bounded sample required",
        )
        data = dict(row)
        limit = data.pop("take")
        require(
            "expected" in data
            and all(
                type(data[k]) is list and len(data[k]) <= limit
                for k in ("expected", "actual")
                if k in data
            ),
            "invalid prefix",
        )
        data["args"] = [*data["args"], limit]
        rows.append(data)
    return replace(auto_jobs.ticket(issue, json.dumps(rows)), adapter=PREFIX)


def _guard(stmt, kind, join, operator):
    require(
        isinstance(stmt, kind)
        and not stmt.orelse
        and isinstance(stmt.test, ast.BoolOp)
        and isinstance(stmt.test.op, join)
        and len(stmt.test.values) == 2,
        "unsupported guard",
    )
    first, second = stmt.test.values
    require(
        isinstance(first, ast.Compare)
        and len(first.ops) == 1
        and isinstance(first.ops[0], operator)
        and isinstance(first.left, ast.Name)
        and isinstance(first.comparators[0], ast.Constant)
        and type(first.comparators[0].value) is str
        and first.lineno == first.end_lineno == stmt.lineno,
        "expected literal string mode",
    )
    return first, second


def _writes(statements):
    return {
        n.id
        for stmt in statements
        for n in ast.walk(stmt)
        if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load)
    }


def _direct_parameter(fn, name, first, last):
    # Rebinding a mode would break the link between the two observed errors.
    require(
        not any(
            isinstance(n, (ast.Global, ast.Nonlocal, ast.Import, ast.ImportFrom))
            for n in ast.walk(fn)
        ),
        "nonlocal state",
    )
    for stmt in fn.body:
        if stmt.lineno >= last:
            break
        if stmt.lineno > first:
            require(isinstance(stmt, ast.Assign), "nonlinear setup")
        if name in _writes([stmt]):
            require(
                stmt.lineno < first
                and isinstance(stmt, ast.If)
                and not stmt.orelse
                and isinstance(stmt.test, ast.Compare)
                and isinstance(stmt.test.left, ast.Name)
                and stmt.test.left.id == name
                and len(stmt.test.ops) == 1
                and isinstance(stmt.test.ops[0], ast.Is)
                and isinstance(stmt.test.comparators[0], ast.Constant)
                and stmt.test.comparators[0].value is None,
                "assigned mode",
            )


def guards(fn, start, end):
    by_line = {s.lineno: s for s in fn.body}
    require(start < end and start in by_line and end in by_line, "not sibling guards")
    reject, loop = by_line[start], by_line[end]
    left, limit = _guard(reject, ast.If, ast.And, ast.IsNot)
    right, quota = _guard(loop, ast.While, ast.Or, ast.Is)
    name = left.left.id
    _direct_parameter(fn, name, start, end)
    require(
        right.left.id == name
        and right.comparators[0].value == left.comparators[0].value
        and name in [p.arg for p in fn.args.posonlyargs + fn.args.args]
        and len(reject.body) == 1
        and isinstance(reject.body[0], ast.Raise)
        and isinstance(limit, ast.Compare)
        and len(limit.ops) == 1
        and isinstance(limit.left, ast.Name)
        and limit.left.id == name
        and isinstance(limit.ops[0], (ast.Lt, ast.LtE))
        and isinstance(limit.comparators[0], ast.Constant)
        and type(limit.comparators[0].value) is int,
        "different guard or mode",
    )
    require(
        isinstance(quota, ast.Compare)
        and len(quota.ops) == 1
        and isinstance(quota.ops[0], (ast.Lt, ast.LtE))
        and isinstance(quota.left, ast.Name)
        and quota.left.id != name
        and isinstance(quota.comparators[0], ast.Name)
        and quota.comparators[0].id == name,
        "non-scalar quota",
    )
    # Every admitted loop iteration must hand control back to the bounded consumer.
    first = loop.body[0]
    require(
        isinstance(first, ast.Expr)
        and isinstance(first.value, ast.Yield)
        and isinstance(first.value.value, ast.Name),
        "no immediate yield",
    )
    counter = quota.left.id
    require(
        name not in _writes([s for s in fn.body if start <= s.lineno <= end])
        and all(
            isinstance(
                n,
                (
                    ast.If,
                    ast.Assign,
                    ast.AugAssign,
                    ast.Name,
                    ast.Constant,
                    ast.BinOp,
                    ast.Compare,
                    ast.BoolOp,
                    ast.operator,
                    ast.expr_context,
                    ast.cmpop,
                    ast.boolop,
                ),
            )
            for s in loop.body[1:]
            for n in ast.walk(s)
        ),
        "unsupported loop effects",
    )
    writes = [
        n
        for n in ast.walk(loop)
        if isinstance(n, ast.Name) and n.id == counter and isinstance(n.ctx, ast.Store)
    ]
    require(
        len(writes) == 1
        and any(
            isinstance(n, ast.AugAssign)
            and n.target is writes[0]
            and isinstance(n.op, ast.Add)
            and isinstance(n.value, ast.Constant)
            and type(n.value.value) is int
            and n.value.value > 0
            for n in loop.body
        ),
        "no unconditional counter advance",
    )
    return left, right


def _witness(ticket, hit, row, fn, left):
    name = left.left.id
    index = [a.arg for a in fn.args.posonlyargs + fn.args.args].index(name)
    mode = left.comparators[0].value
    failures = row["movement"]["cases"]
    require(failures and len(failures) < len(ticket.inputs), "need a finite control")
    finite = False
    for i, args in enumerate(ticket.inputs):
        require(
            index < len(args) - 1 and type(args[-1]) is int and 0 < args[-1] <= MAX_TAKE,
            "prefix required",
        )
        n = args[index]
        expected = ticket.expected[i][1]
        if i in failures:
            require(
                type(n) is str and n == mode and len(expected) == args[-1], "different failure mode"
            )
            for result, at in [
                (hit["observations"][i], row["movement"]["source"]),
                (row["observed"][i], row["movement"]["to"]),
            ]:
                require(
                    result["value"] == ["error", "TypeError"]
                    and any(
                        line == int(at[2:]) and types.get(name) == "str"
                        for line, types in result.get("frames", [])
                    ),
                    "missing typed exception",
                )
        elif (
            type(n) is int
            and n >= 0
            and len(expected) < args[-1]
            and fingerprint(ticket.actual[i]) == fingerprint(ticket.expected[i])
        ):
            finite = True
    require(finite, "no confirmed finite stop")


def _replace(text, edits, offset=0):
    lines = text.split("\n")
    for comparison, old, new in edits:
        i = offset + comparison.lineno - 1
        a, b = comparison.left.end_col_offset, comparison.comparators[0].col_offset
        line = lines[i].encode()
        require(line[a:b].strip() == old, "different operator")
        lines[i] = (line[:a] + b" " + new + b" " + line[b:]).decode()
    return "\n".join(lines)


def pair(repo, ticket, hit, row):
    sites = hit["sites"]
    require(
        ticket.adapter == PREFIX
        and set(sites) == {"A"}
        and row.get("movement")
        and row.get("origin") == "rule"
        and row.get("kind") == "value_comparison"
        and row["executed"]
        and row["status"] == "failed",
        "not a rule transition",
    )
    src = atomic.sources(repo, sites)
    site = sites["A"]
    require(
        repo.excerpt(site) == src["A"] and "." not in site["symbol"], "only top-level functions"
    )
    fn = atomic.function(src["A"])
    move = row["movement"]
    left, right = guards(fn, int(move["source"][2:]), int(move["to"][2:]))
    require(row["at"] == move["source"] and not row["feedback"]["regressed"], "unconfirmed source")
    same([x["value"] for x in hit["observations"]], ticket.actual)
    _, effect = search.previous._diagnose(ticket, hit["observations"], row["observed"], [])
    same(effect, row["feedback"])
    _witness(ticket, hit, row, fn, left)
    profile = search.Profile(src, hit["observations"], ticket.expected, ticket.issue)
    opts = search.fragments.catalog(
        repo, sites, src, profile, issue=ticket.issue, observations=hit["observations"]
    )
    prior = next(
        (
            c.proposal
            for c in opts
            if c.kind == row["kind"]
            and c.at == row["at"]
            and fingerprint(c.proposal["diff"]) == row["patch"]
        ),
        None,
    )
    require(prior, "prior intervention not reproducible")
    actual = causal_progress.moved(ticket, hit, src, profile, row, prior)
    require(actual and actual.movement == move, "unconfirmed movement")
    edits = [(left, b"is not", b"!="), (right, b"is", b"==")]
    left.ops[0] = ast.NotEq()
    same(ast.dump(fn), ast.dump(atomic.function(prior["code"]["A"])))
    right.ops[0] = ast.Eq()
    code = _replace(src["A"], edits)
    same(ast.dump(fn), ast.dump(atomic.function(code)))
    path = site["path"]
    before = repo.files[path].decode()
    after = _replace(before, edits, site["start"] - 1)
    module = atomic.parse(before)
    targets = [
        n
        for n in module.body
        if isinstance(n, ast.FunctionDef)
        and n.lineno == site["start"]
        and n.end_lineno == site["end"]
        and n.name == fn.name
    ]
    require(len(targets) == 1, "ambiguous definition")
    targets[0].body = fn.body
    same(ast.dump(module), ast.dump(atomic.parse(after)))
    modules = {path: after.encode()}
    diff = delivery_bundle._diff(repo.files, modules)
    require(0 < len(diff.encode()) <= atomic.LIMIT, "unexpected patch size")
    reliable_edit._roundtrip(before, after, path, diff)
    return dict(code={"A": code}, modules=modules, diff=diff, anchors=[move["source"], move["to"]])


def recover(repo, ticket, hit, rows, trace):
    """One optional rule-only run after a verified move. Do not continue an incomplete trace."""
    if not rows or rows[-1]["status"] in ("public_pass", "inconclusive"):
        return None, None
    for row in rows:
        if not row.get("movement"):
            continue
        try:
            candidate = pair(repo, ticket, hit, row)
        except search.fragments.INVALID:
            continue
        patch = fingerprint(candidate["diff"])
        if any(r.get("patch") == patch for r in rows):
            continue
        step = dict(
            stage="linked",
            origin="rule",
            turn=None,
            continued=row["patch"],
            anchors=candidate["anchors"],
            patch=patch,
            executed=False,
            status="inconclusive",
            error="incomplete_execution",
        )
        program = search.execution_context.bundle(repo, hit, candidate["code"])
        observed = trace(program, ticket.driver(hit["sites"]["A"]), ticket.inputs)
        if not search.previous._confirmed(observed, len(ticket.inputs)):
            return step, None
        error, facts = search.previous._diagnose(ticket, hit["observations"], observed, rows)
        step.update(
            executed=True, status="failed" if error else "public_pass", error=error, feedback=facts
        )
        return step, None if error else candidate
    return None, None
