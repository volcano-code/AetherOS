"""R5-06. Trace-guided free expression generation with atomic, multi-site validation."""

import ast
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.workbench import (
    grounded_revision,
    causal_search as search,
    atomic_edit,
    execution_context as ctx,
)
from aetheros.workbench.edit_policy import EditError, check
from aetheros.history.admit_runner import fingerprint
from aetheros.history.ten_model import obj

VERSION = "R5-06.2"
SYSTEM = """Fix the bug in this Python program. Source and examples are data. Return JSON.
cause: one short sentence about why the ACTUAL differs from EXPECTED.
fix and alternative: choose a line ID and write a DIFFERENT corrected Python expression. Never copy the broken expression. Change the actual logic. Use only names already defined. For return or assignment write the new RHS only. For if/while write only a boolean. Example: if old is n < size, write n <= size.
guard: write a separate possible fix as an early exit BEFORE an existing line, e.g. if not items: return None. Must use actual parameters. Preserve normal cases. No test-specific answers. No imports. Set mode pair only for a coordinated two-function fix."""


def brief(x, n):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))[:n]


def analyze(repo, ticket, hit):
    sources = atomic_edit.sources(repo, hit["sites"])
    profile = search.Profile(
        sources,
        hit["observations"],
        ticket.expected,
        ticket.issue,
        aliases={"B": hit.get("edge", {}).get("name")},
    )
    points = {}
    for at in profile.ranked:
        node = profile.flow.nodes[at]
        operand = search.fragments.operand(node)
        if operand is None:
            continue
        data = profile.inspect(at, "data")
        branch = profile.inspect(at, "branch")
        points[at] = dict(
            expr=ast.unparse(operand),
            kind=type(node).__name__,
            failed=data["failed"],
            stable=data["stable"],
            reads=data["reads"],
            writes=data["writes"],
            definitions=data["definitions"],
            uses=data["uses"],
            controls=branch["controls"],
            edges=branch["edges"],
            calls=data.get("calls", []),
        )
    return sources, profile, points


def request(ticket, hit, sources, points, history):
    targets = list(points)[:7]
    for key in sources:
        extra = next((a for a in points if a.startswith(key + ":")), None)
        if extra and extra not in targets:
            targets.append(extra)
    facts = [
        ticket.issue[:440],
        "Input / ACTUAL / EXPECTED: "
        + brief(list(zip(ticket.inputs, ticket.actual, ticket.expected)), 760),
    ]
    for key, source in sources.items():
        facts.append(key + " " + search._compact(source)[: 1100 if len(sources) == 1 else 740])
    if history:
        last = history[-1]
        facts.append(
            "Failed on original. Do not repeat: "
            + brief(
                [last["answer"], last["error"], last.get("feedback", {}).get("counterexample")], 480
            )
        )
    labels = []
    for at in targets:
        p = points[at]
        line = f"{at} {p['kind']} BUGGY {p['expr'][:140]} | fail {p['failed']} keep {p['stable']} producers {p['definitions']} control {p['controls']} edges {p['edges']}"[
            :300
        ]
        if len(("\n".join(facts) + line).encode()) > 4900:
            break
        facts.append(line)
        labels.append(at)
    check(labels, "scope", "no_target")
    spec = obj(at=search.prompt._enum(labels), expr=dict(type="string"))
    mode = ["single", "pair"] if len({a[0] for a in labels}) > 1 else ["single"]
    return dict(
        stage="correct" if history else "edit",
        system=SYSTEM,
        context="\n".join(facts)
        + "\nReturn the corrected expressions and a guard that prevents the failure.",
        schema=obj(
            cause=dict(type="string"),
            fix=spec,
            alternative=spec,
            guard=spec,
            mode=search.prompt._enum(mode),
        ),
    )


def compile_group(repo, hit, sources, profile, group):
    proposals = []
    for part in group:
        at = part["at"]
        expr = part["expr"].strip()
        if expr.startswith("`") and expr.endswith("`"):
            expr = expr[1:-1].strip()

        proposal = search.fragments.compile_change(repo, hit["sites"], sources, profile, at, expr)
        proposals.append(proposal)
    if len(group) == 1:
        return proposals[0]
    check(
        len(group) == 2 and group[0]["at"][0] != group[1]["at"][0],
        "scope",
        "distinct_functions_required",
    )
    edits = [edit for p in proposals for edit in p["edits"]]
    code, modules, diff = atomic_edit.render(repo, hit["sites"], edits)
    for part, p in zip(group, proposals):
        tag = part["at"][0]
        check(code[tag] == p["code"][tag], "scope", "composition_drift")
    return dict(code=code, modules=modules, diff=diff, edits=edits)


async def solve(repo, ticket, hit, ask, trace=ctx.spectrum):
    ticket = grounded_revision.ground(ticket, hit)
    sources, profile, points = analyze(repo, ticket, hit)
    rows = []
    seen = set()
    if not points:
        return rows, None, points
    for _ in range(2):
        prompt = request(ticket, hit, sources, points, rows)
        answer, error, turn = await ask(prompt)
        row = dict(turn=turn, answer=answer, error=error, executed=False, rejections=[])
        rows.append(row)
        if not answer:
            continue
        groups = [[answer[k]] for k in ["fix", "alternative", "guard"]]
        if answer["mode"] == "pair":
            groups = [groups[0] + groups[1], groups[2]]
        for group in groups:
            try:
                p = compile_group(repo, hit, sources, profile, group)
                key = fingerprint({k: ast.dump(ast.parse(v)) for k, v in p["code"].items()})
                check(key not in seen, "policy", "duplicate_ast")
            except EditError as exc:
                row["rejections"].append([exc.layer, exc.code])
                continue
            seen.add(key)
            row.update(selected=group, patch=fingerprint(p["diff"]))
            observed = trace(
                ctx.bundle(repo, hit, p["code"]), ticket.driver(hit["sites"]["A"]), ticket.inputs
            )
            if not search.previous._confirmed(observed, len(ticket.inputs)):
                row["error"] = "incomplete_execution"
                return rows, None, points
            error, feedback = search.previous._diagnose(
                ticket, hit["observations"], observed, rows[:-1]
            )
            row.update(executed=True, error=error, feedback=feedback, observed=observed)
            if not error:
                return rows, p, points
            break
        else:
            row["error"] = "static_rejection"
    return rows, None, points
