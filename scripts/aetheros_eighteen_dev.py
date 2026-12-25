"""Check old failures using only their original proposals. No new model calls."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.aetheros_seventeen import check, trial
from aetheros.workbench import statement_edit, long_edit
from aetheros.history.admission import require, save_new


def repeat(roots):
    plan, frozen, _ = check(trial, "")
    results = {}
    for t in trial.tasks():
        k = t["id"]
        if k not in ("D02", "D06", "D07"):
            continue
        repo, ticket = trial.public(t, roots, plan)
        arm = frozen["records"][k]["audit"]["arms"]["agent"]
        original = arm["turns"][1]
        edits = json.loads(original["response"])["edits"]
        sites = arm["sites"]
        outcome = dict(
            original=original["sha256"],
            previous=arm["rejected"][0]["error"] if arm["rejected"] else "passed",
        )
        results[k] = outcome
        changes = statement_edit.apply(repo, sites, edits)
        if k == "D02":
            try:
                statement_edit.render(repo, sites, changes)
            except ValueError as exc:
                require(str(exc) == "protected_effect", "lost effect protection")
                outcome["diagnostic"] = str(exc)
                continue
            raise ValueError("changed original protected block")
        _, diff = statement_edit.render(repo, sites, changes)
        if k == "D06":
            old = long_edit.source(repo, sites["A"])
            start, end = statement_edit.ranges(old)["2"]
            require(end > start and outcome["previous"] == "compile_error", "wrong regression")
            outcome["range"] = [start, end]
        rows = trial.CASES[k].rows
        obs = trial.observe(changes["A"], ticket.driver(sites["A"]), rows)
        require(
            trial.fingerprint(obs) == trial.fingerprint(plan["controls"][k]["after"]),
            "output mismatch",
        )
        outcome.update(diff_sha256=trial.fingerprint(diff), matched=len(rows))
    return dict(development_only=True, records=results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repositories", type=Path, nargs=3)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    data = repeat({p.name.removesuffix(".git"): p for p in args.repositories})
    if args.output:
        save_new(args.output, data)
    else:
        require(
            data == json.loads((trial.EV.parent / "r4-18/development.json").read_bytes()),
            "development drift",
        )
    print(json.dumps(data))
