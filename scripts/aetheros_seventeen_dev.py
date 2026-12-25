"""R4-16 post-hoc regression only. No model calls or edits to historical results."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.aetheros_sixteen import load, trial
from aetheros.history.admission import require, save_new
from aetheros.history.thirteen_oracle import observe
from aetheros.workbench import long_edit, repair_rules


def regression(roots):
    plan, frozen, report = map(load, ("plan", "frozen", "report"))
    trial.validate(plan)
    records = {}
    for t in trial.tasks():
        k = t["id"]
        repo, ticket = trial.public(t, roots, plan)
        audit = frozen["records"][k]["audit"]["arms"]
        arm = audit["rules"]
        sites = arm["sites"]
        require(report["grades"][k]["located"], "expected old target")
        text = long_edit.source(repo, sites["A"])
        pool = repair_rules.generate(text, ticket.issue, arm["rank"])
        valid = []
        for option in pool:
            try:
                long_edit.render(repo, sites, {"A": option.code})
            except (SyntaxError, ValueError, OverflowError, RecursionError):
                continue
            valid.append(option.family)
        records[k] = dict(
            previous_attempts=len(arm["attempts"]),
            pool=len(pool),
            accepted=len(valid),
            families=sorted(set(valid)),
        )
        if k == "C04":
            failed = audit["agent"]
            require(
                failed["rejected"][0]["error"] == "protected_effect", "expected protected filter"
            )
            receipt = failed["turns"][1]
            changes = long_edit.apply(repo, sites, json.loads(receipt["response"])["edits"])
            _, patch = long_edit.render(repo, sites, changes)
            require(set(changes) == {"A"}, "unexpected edits")
            case = trial.CASES[k]
            out = observe(changes["A"], ticket.driver(sites["A"]), case.rows)
            ctrl = plan["controls"][k]
            require(
                trial.fingerprint(out) == trial.fingerprint(ctrl["after"]), "predicate regression"
            )
            records[k]["previously_rejected"] = dict(
                receipt=receipt["sha256"],
                patch=trial.fingerprint(patch),
                public=len(ctrl["public"]),
                withheld=len(ctrl["hidden"]),
                all_matched=True,
            )
    return dict(development_only=True, records=records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repositories", nargs=2, type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = regression({p.name.removesuffix(".git"): p for p in args.repositories})
    if args.output:
        save_new(args.output, result)
    else:
        path = trial.EV.parent / "r4-17" / "development.json"
        require(result == json.loads(path.read_bytes()), "development drift")
    print(json.dumps(result))
