"""Post-disclosure diagnostic. No model, candidate scoring or execution.

Give the editor the exact target and reference AST. Try direct replacements
for one to three registered expression anchors. This only describes these
specific rewrites. A different patch may solve the same problem.
"""

import ast
from collections import Counter

from aetheros.workbench import expression_edit as editor, recovery_agent
from aetheros.workbench.local_repository import Repository

from . import blind_score, ten_patch
from .admission import require
from .admit_runner import fingerprint


def token(expr):
    return type(expr), editor.position(expr)


def align(old, new, slots, budget=3):
    """Enumerate non-overlapping covers in source AST order, never an edit of an edit."""
    if not isinstance(old, (list, ast.AST)):
        return [()] if type(old) is type(new) and old == new else []
    choices = []
    if isinstance(old, ast.expr) and isinstance(new, ast.expr):
        if ast.dump(old) == ast.dump(new):
            return [()]
        if token(old) in slots and budget:
            choices.append(((slots[token(old)], ast.unparse(new)),))
    if type(old) is not type(new):
        return choices
    if isinstance(old, list):
        if len(old) != len(new):
            return choices
        fields = zip(old, new)
    else:
        fields = ((getattr(old, key, None), getattr(new, key, None)) for key in old._fields)
    options = [()]
    for a, b in fields:
        child = align(a, b, slots, budget)
        options = [
            left + right for left in options for right in child if len(left) + len(right) <= budget
        ]
        if not options:
            break
    return choices + options


def behavior(fn):
    # This comparison is limited to declarations and bodies of the chosen
    # functions. A changed decorator or helper outside the function is out of scope.
    fn.decorator_list = []
    if ast.get_docstring(fn) is not None:
        del fn.body[0]
    return fn


def inspect(root, task):
    repo = Repository.open(str(root) + "::" + task["parent"])
    (site,) = [
        c for c, *_ in repo.index if c["path"] == task["path"] and c["start"] == task["lines"][0]
    ]
    old = behavior(ten_patch._function(repo.files[site["path"]].decode(), site))
    fixed = blind_score.oracle.function(root, task, True)[0]
    new = behavior(ast.parse(fixed).body[0])
    sites = {"A": site}
    try:
        table = editor.catalog(repo, sites)
    except ValueError as exc:
        return dict(result="catalog_refused", anchors=0, plans=0, failures=[str(exc)])
    positions = {token(v.node): k for k, v in table.items()}
    plans = [p for p in align(old, new, positions) if p]
    failures = set()
    accepted = 0
    for plan in plans:
        raw = [dict(at=key, new=value) for key, value in plan]
        try:
            code, _, _, _ = recovery_agent.decode(repo, sites, table, raw)
            actual = behavior(ast.parse(code["A"]).body[0])
            require(ast.dump(actual) == ast.dump(new), "different_body")
            accepted += 1
        except (ValueError, SyntaxError, RecursionError, OverflowError) as exc:
            failures.add(str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
    result = "accepted" if accepted else ("validator_refused" if plans else "outside_search")
    return dict(result=result, anchors=len(table), plans=len(plans), failures=sorted(failures))


def aggregate(answer, report, rows):
    require(list(answer["tasks"]) == report["registered"] == list(rows), "incomplete diagnosis")
    require(
        all(
            v["result"] in ("catalog_refused", "outside_search", "validator_refused", "accepted")
            and (v["plans"] > 0) == (v["result"] in ("accepted", "validator_refused"))
            for v in rows.values()
        ),
        "inconsistent classification",
    )
    return dict(
        scope="post_disclosure_expression_diagnostic",
        report=fingerprint(report),
        controls=fingerprint(answer),
        counts=dict(Counter(v["result"] for v in rows.values())),
        rows=rows,
    )


def diagnose(roots=None):
    inputs = blind_score.open_seal()
    report = blind_score.read(blind_score.EV / "report.json")
    blind_score.verify(*inputs, report)
    answer = inputs[-1]
    if roots is None:
        rows = blind_score.read(blind_score.EV / "diagnosis.json")["rows"]
    else:
        blind_score.check_history(answer, roots)
        rows = {k: inspect(roots[t["repo"].split("/")[1]], t) for k, t in answer["tasks"].items()}
    return aggregate(answer, report, rows)
