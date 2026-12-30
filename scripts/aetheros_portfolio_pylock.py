"""Replay the blocked pylock test with local tomli_w, preserving frozen results."""

import argparse
import asyncio
from dataclasses import replace
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import aetheros_portfolio_score as score
from scripts.aetheros_portfolio_study import EV, read, write, same, fingerprint
from aetheros.history.admit_runner import hashes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots", type=Path)
    parser.add_argument("deps", type=Path)
    args = parser.parse_args()
    files = {
        "tomli_w/" + n: (args.deps / "tomli_w" / n).read_bytes()
        for n in ("__init__.py", "_writer.py")
    }

    def augment(plan, name):
        same(name, "packaging")
        deps = plan.deps | files
        return replace(
            plan,
            deps=deps,
            description=dict(plan.description, dependency_digest=fingerprint(hashes(deps))),
        )

    k = "T06"
    item = read(EV / "tickets.json")[k]
    programs = asyncio.run(
        score.reconstruct(
            args.roots, {k: item}, read(EV / "plan.json"), read(EV / "batch.json"), False
        )
    )
    with patch.object(score, "supplement", augment):
        groups = score.upstream(
            args.roots / "packaging.git", item, read(EV / "answers.json")[k], programs[k]
        )["groups"]
    prior = read(EV / "checks.json")[k]["native"]["groups"]
    same(sorted(groups), sorted(prior))
    for selector, rows in groups.items():
        same(sorted(rows), sorted(prior[selector]))
        for arm, row in rows.items():
            old = prior[selector][arm]
            same(old["missing"], "tomli_w")
            for key in ("source", "image"):
                same(old[key], row[key])
    verdicts = {a: score.native.verdict(groups, a) for a in programs[k]}
    print(verdicts)
    path = EV / "pylock.json"
    result = dict(files=hashes(files), groups=groups, verdicts=verdicts)
    if path.exists():
        same(read(path), result)
    else:
        write(path, result)


if __name__ == "__main__":
    main()
