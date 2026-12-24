"""Post-study shadow check for rejected filter predicates. No workbench approval or model call."""

import argparse
import ast
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.aetheros_sixteen import load, trial, sixteen_score
from aetheros.history.admission import require, save_new
from aetheros.history.snapshot import digest
from aetheros.history.thirteen_oracle import observe
from aetheros.workbench import coedit


def guarded_filter(original, candidate):
    """Only allow an empty-container exception to an existing membership predicate."""
    before, after = ast.parse(original), ast.parse(candidate)
    compile(after, "<review>", "exec", dont_inherit=True)
    fn = before.body[0]
    params = {arg.arg for arg in fn.args.args + fn.args.posonlyargs}
    require(len(after.body) == 1 and isinstance(fn, ast.FunctionDef), "bad scope")
    lambdas = [node for node in ast.walk(after) if isinstance(node, ast.Lambda)]
    require(len(lambdas) == 1, "expected one predicate")
    predicate = lambdas[0]
    require(
        any(
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id == "filter"
            and len(n.args) == 2
            and n.args[0] is predicate
            for n in ast.walk(after)
        ),
        "not a filter",
    )
    expr = predicate.body
    require(
        isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.Or) and len(expr.values) == 2,
        "expected disjunction",
    )
    membership, empty = expr.values
    require(
        isinstance(membership, ast.Compare)
        and len(membership.ops) == 1
        and isinstance(membership.ops[0], ast.In)
        and isinstance(membership.comparators[0], ast.Name),
        "not membership",
    )
    name = membership.comparators[0].id
    require(
        isinstance(empty, ast.UnaryOp)
        and isinstance(empty.op, ast.Not)
        and isinstance(empty.operand, ast.Name)
        and empty.operand.id == name
        and name in params
        and not any(isinstance(n, ast.arg) and n.arg == name for n in ast.walk(predicate.args)),
        "new dependency",
    )
    predicate.body = membership
    require(ast.dump(before) == ast.dump(after), "other changes")


async def review(roots):
    plan, frozen, report = [load(n) for n in ("plan", "frozen", "report")]
    await sixteen_score.score(roots, plan, frozen, report)
    k = "C04"
    task = next(t for t in trial.tasks() if t["id"] == k)
    repo, ticket = trial.public(task, roots, plan)
    arm = frozen["records"][k]["audit"]["arms"]["agent"]
    require(
        arm["rejected"][0]["error"] == "protected_effect" and arm["selected"] is None,
        "different rejection",
    )
    receipt = arm["turns"][1]
    edits = json.loads(receipt["response"])["edits"]
    sites = arm["sites"]
    code = coedit.apply(repo, sites, edits)
    require(set(code) == {"A"} and report["grades"][k]["located"], "unexpected location")
    guarded_filter(coedit.source(repo, sites["A"]), code["A"])
    case = trial.CASES[k]
    obs = observe(code["A"], ticket.driver(sites["A"]), case.rows)
    ctrl = plan["controls"][k]

    def results(indices):
        return dict(
            total=len(indices),
            matched=sum(
                trial.fingerprint(obs[i]) == trial.fingerprint(ctrl["after"][i]) for i in indices
            ),
        )

    return dict(
        case=k,
        post_hoc=True,
        workbench_enabled=False,
        receipt=receipt["sha256"],
        candidate=digest(code["A"].encode()),
        public=results(ctrl["public"]),
        withheld=results(ctrl["hidden"]),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repositories", nargs=2, type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    data = asyncio.run(review({p.name.removesuffix(".git"): p for p in args.repositories}))
    print(json.dumps(data))
    if args.output:
        save_new(args.output, data)
