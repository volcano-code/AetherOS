"""Supplementary upstream replay. Preserve original sources, selectors and frozen scores."""

import argparse
import asyncio
from dataclasses import replace
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import aetheros_contrast_score as score
from scripts.aetheros_causal_subtests import adapted
from scripts.aetheros_contrast_study import EV, read, write, require, same, fingerprint
from aetheros.history.admit_runner import hashes
from aetheros.workbench import native_snapshot, native_tests

METADATA = {
    "humanize-0+offline.dist-info/METADATA": b"Metadata-Version: 2.1\nName: humanize\nVersion: 0+offline\n"
}


def supplement(plan, name):
    if name != "humanize":
        return plan
    require(not plan.deps.keys() & METADATA.keys(), "metadata overlap")
    deps = plan.deps | METADATA
    return replace(
        plan,
        deps=deps,
        description=dict(plan.description, dependency_digest=fingerprint(hashes(deps))),
    )


def run(roots, tickets, batch, plan, original):
    runner = adapted()
    programs = asyncio.run(score.reconstruct(roots, tickets, batch, plan, False))
    results = {}
    for k, item in tickets.items():
        checks = original[k]["native"]
        if not checks:
            continue
        fixed = read(EV / "answers.json")[k]["fixed"]
        root = roots / (item["repo"] + ".git")
        specs = [str(root) + "::" + v for v in (item["parent"], fixed)]
        parent, ref = map(score.study.Repository.open, specs)
        registry = native_snapshot.Registry(
            {parent.key: specs[0], ref.key: specs[1]}, [parent, ref]
        )
        groups = {}
        for selector, traces in checks["groups"].items():
            initial = registry.compare(parent.key, ref.key, selector.partition("::")[0])
            initial = replace(initial, description=dict(initial.description, suite=selector))
            current = supplement(initial, item["repo"])
            sides = dict(parent=current.parent, reference=current.reference)
            for arm in original[k]["held"]:
                sides[arm] = current.parent | programs[k, arm][1]
            groups[selector] = {}
            for side, files in sides.items():
                same(fingerprint(hashes(files)), traces[side]["source"])
                same(native_tests.environment(initial), traces[side]["environment"])
                row = runner.run(current, files)
                require(row.get("cleaned") and row.get("exited"), "incomplete execution")
                groups[selector][side] = {
                    field: v
                    for field, v in row.items()
                    if field not in ("cleaned", "exited", "duration_ms", "run")
                }
        results[k] = groups
        print(
            k,
            {a: score.causal_native.native.verdict(groups, a) for a in original[k]["held"]},
            flush=True,
        )
    return results


def recount(original, results):
    same(sorted(results), sorted(k for k, v in original.items() if v["native"]))
    verdicts = {}
    for k, groups in results.items():
        before = original[k]["native"]["groups"]
        same(sorted(groups), sorted(before))
        for target, rows in groups.items():
            same(sorted(rows), sorted(before[target]))
            for side, row in rows.items():
                old = before[target][side]
                for field in ("source", "backend", "image"):
                    same(row[field], old[field])
                require(row["environment"] != old["environment"], "unchanged runner")
        verdicts[k] = {
            a: score.causal_native.native.verdict(groups, a) for a in original[k]["held"]
        }
    return dict(original=fingerprint(original), results=results, verdicts=verdicts)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--roots", type=Path)
    args = p.parse_args()
    dest = EV / "supplement.json"
    original = read(EV / "checks.json")
    results = (
        run(
            args.roots,
            read(EV / "tickets.json"),
            read(EV / "batch.json"),
            read(EV / "plan.json"),
            original,
        )
        if args.roots
        else read(dest)["results"]
    )
    report = recount(original, results)
    if args.roots and not dest.exists():
        write(dest, report)
    same(read(dest), report)
    print(report["verdicts"])
