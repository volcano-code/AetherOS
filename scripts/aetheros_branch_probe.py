"""Offline diagnosis only. Never export a forced condition as a patch or score it as a fix."""

import ast
from copy import deepcopy
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import aetheros_intervention as engine
from aetheros.history.reliable_study import Witness
from aetheros.history.fourteen_score import same
from aetheros.history.admission import require


def force(node, fn, value):
    """Evaluate the existing predicate, then force only the decision. Never force loops."""
    require(isinstance(node, ast.If) and type(value) is bool, "if statement only")
    expr = ast.BoolOp(
        op=ast.Or() if value else ast.And(), values=[node.test, ast.Constant(value=value)]
    )
    clone = deepcopy(fn, {id(node.test): expr})
    code = ast.unparse(clone) + "\n"
    same(ast.dump(ast.parse(code).body[0]), ast.dump(clone))
    return code


def diagnose(repo, ticket, hit, trace):
    if not hit:
        return dict(status="unlocated")
    _, profile, _ = engine.base.analyze(repo, ticket, hit)
    at = next(
        (
            a
            for a in profile.ranked
            if isinstance(profile.flow.nodes[a], ast.If)
            and profile.visits[a].intersection(profile.failed)
        ),
        None,
    )
    if not at:
        return dict(status="no_executed_if")
    tag = at.split(":")[0]
    node = profile.flow.nodes[at]
    fn = profile.flow.functions[tag]
    result = dict(at=at, predicate=ast.unparse(node.test)[:140], runs=[])
    driver = ticket.driver(hit["sites"]["A"])
    # Require an unchanged AST round trip to reproduce every public outcome first.
    for value in (None, False, True):
        try:
            source = ast.unparse(fn) + "\n" if value is None else force(node, fn, value)
            code = engine.ctx.bundle(repo, hit, {tag: source})
        except (ValueError, SyntaxError, RecursionError):
            return dict(**result, status="unsupported")
        obs = trace(code, driver, ticket.inputs)
        if not engine.search.previous._confirmed(obs, len(ticket.inputs)):
            return dict(**result, status="incomplete")
        error, feedback = engine.search.previous._diagnose(ticket, hit["observations"], obs, [])
        if value is None:
            if error != "ineffective_output":
                return dict(**result, status="baseline_drift")
            continue
        result["runs"].append(
            dict(
                force=value,
                repaired=feedback["repaired"],
                regressed=feedback["regressed"],
                exceptions=feedback["exceptions"],
                outcomes=feedback["outcomes"],
            )
        )
    runs = result["runs"]
    if any(r["repaired"] and not r["regressed"] and not r["exceptions"] for r in runs):
        status = "useful_direction"
    elif any(r["repaired"] for r in runs):
        status = "mixed"
    else:
        status = "neither_constant_repairs"
    return dict(**result, status=status)


def main():
    import argparse
    from collections import Counter
    from scripts.aetheros_intervention_study import EV, score, st

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("roots", type=Path)
    p.add_argument("--replay", action="store_true")
    args = p.parse_args()
    roots = {q.stem: q for q in args.roots.glob("*.git")}
    target = EV / "branches.json"
    old = score.read(target) if args.replay else None
    cases = {}
    for scope in st.POPULATIONS:
        hits = st.locations(scope)
        for key, item in st.public(scope)["tickets"].items():
            name = scope + key
            witness = (
                Witness(None, old["cases"][name]["calls"]) if old else Witness(engine.ctx.spectrum)
            )
            report = diagnose(*st.prior.base.protocol.inputs(roots, item), hits[key], witness)
            cases[name] = dict(report=report, calls=witness.close())
            print(name, report["status"], flush=True)
    totals = dict(Counter(r["report"]["status"] for r in cases.values()))
    data = dict(cases=cases, totals=totals)
    if old:
        same(data, old)
    else:
        score.write(target, data)
    print(totals)


if __name__ == "__main__":
    main()
