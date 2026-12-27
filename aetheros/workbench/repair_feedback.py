"""Evidence from public executions only. The generator never receives an independent verdict."""

import ast
from dataclasses import asdict
import re

from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint
from aetheros.history.fourteen_trace import failures
from .expression_prompt import short


def _path(row):
    events = row["events"]
    require(
        type(events) is list
        and 0 < len(events) < 256
        and all(
            type(e) is list
            and len(e) == 3
            and type(e[0]) is int
            and e[0] > 0
            and e[1] in ("exception", "return", "line")
            and type(e[2]) is str
            for e in events
        ),
        "invalid public execution path",
    )
    value = row["value"]
    require(
        type(value) is list and len(value) == 2 and value[0] in ("value", "error"),
        "missing public result",
    )
    if value[0] == "error":
        require(
            type(value[1]) is str and re.fullmatch(r"\w{1,120}", value[1]), "invalid exception type"
        )
    return [e[:2] for e in events]


def _case(ticket, index, observed, path):
    kind, value = observed["value"]
    expected = ticket.expected[index]
    # Use the actual exception line when present. A return is an exit, not proof of root cause.
    target = "exception" if kind == "error" else "return"
    line = next((n for n, event in reversed(path) if event == target), path[-1][0])
    case = dict(
        index=index,
        line=line,
        exception=value if kind == "error" else None,
        path=[e[0] for e in path[-8:]],
        args=short(repr(ticket.inputs[index]), 98),
        actual=short(repr(observed["value"]), 128),
        expected=short(repr(expected), 128),
    )
    if kind == expected[0] == "value" and isinstance(value, str) and isinstance(expected[1], str):
        other = expected[1]
        pos = next(
            (i for i, (a, b) in enumerate(zip(value, other)) if a != b), min(len(value), len(other))
        )
        case["delta"] = dict(
            offset=pos,
            actual=short(repr(value[pos : pos + 18]), 52),
            expected=short(repr(other[pos : pos + 18]), 52),
        )
    return case


def capture(*, ticket, sites, before, patch, program, edits, after):
    """Bind an observed candidate to source sites, original examples, program and all results."""
    n = len(ticket.inputs)
    require(
        0 < n == len(before) == len(ticket.expected)
        and type(after) is list
        and len(after) == n
        and edits
        and type(patch) is str
        and re.fullmatch("[0-9a-f]{64}", patch),
        "incomplete execution",
    )
    paths = [_path(r) for r in after]
    bad = failures(after, ticket.expected)
    was = set(failures(before, ticket.expected))
    record = dict(
        batch=fingerprint([asdict(ticket), sites, before]),
        patch=patch,
        edit=fingerprint(edits),
        program=fingerprint(program),
        syntax=fingerprint(ast.dump(ast.parse(program), include_attributes=False)),
        edits=[dict(at=short(e["at"], 32), new=short(e["new"], 196)) for e in edits],
        outputs=fingerprint([r["value"] for r in after]),
        paths=fingerprint(paths),
        trace=fingerprint(after),
        broken=bad,
        passing=sorted(set(range(n)) - set(bad)),
        regressed=sorted(set(bad) - was),
        repaired=sorted(was - set(bad)),
        cases=[_case(ticket, i, after[i], paths[i]) for i in bad],
    )
    return dict(record, receipt=fingerprint(record))


def validate(record, **facts):
    require(fingerprint(capture(**facts)) == fingerprint(record), "candidate execution mismatch")


def public_summary(record):
    """No values, source code, exception text, or failure samples in the project history."""
    return {k: v for k, v in record.items() if k not in ("cases", "edits")}


def progress(history, record):
    require(all(r["batch"] == record["batch"] for r in history), "cross-task execution")
    if any(r["syntax"] == record["syntax"] for r in history):
        return "same_ast"
    if not record["broken"]:
        return "public_pass"
    if any((r["outputs"], r["paths"]) == (record["outputs"], record["paths"]) for r in history):
        return "same_execution"
    if any(r["outputs"] == record["outputs"] for r in history):
        return "same_output"
    if record["regressed"]:
        return "regression"
    if history and set(record["broken"]) < set(history[-1]["broken"]):
        return "fewer_failures"
    return "changed" if history else "initial_failure"


def explain(record):
    """Bound fields independently so long values cannot push failures out of context."""
    edits = " | ".join(e["new"] for e in record["edits"])
    lines = [
        "Executed edit: " + short(edits, 415),
        "Public rows (zero based): broken "
        + str(record["broken"])
        + ", passing "
        + str(record["passing"])
        + ", regressed "
        + str(record["regressed"])
        + ", repaired "
        + str(record["repaired"])
        + ".",
    ]
    cases = sorted(record["cases"], key=lambda c: c["index"] not in record["regressed"])
    for case in cases[:2]:
        delta = case.get("delta")
        hint = (
            f" First differing character at {delta['offset']}: {delta['actual']} -> {delta['expected']}."
            if delta
            else ""
        )
        lines.append(
            f"Row {case['index']}, target line {case['line']}, path {case['path']}: "
            f"args {case['args']} observed {case['actual']} expected {case['expected']}." + hint
        )
    return short("\n".join(lines), 1800)
