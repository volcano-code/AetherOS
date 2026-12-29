#!/usr/bin/env python3
"""Audit the packaging proposal on the original four methods with an unused import removed.

This supplemental check never replaces the original dependency_missing verdict.
"""

import argparse
import ast
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.history.admit_runner import fingerprint, hashes  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402
from aetheros.history.snapshot import digest  # noqa: E402
from scripts import aetheros_causal_direct_score as score  # noqa: E402
from scripts.aetheros_causal_compat import overlay  # noqa: E402

PATH = "tests/test_tags.py"
FILE = score.EV / "tag-tests.json"
ORIGINAL = "1cae17f9cd58c10f770f8ca41392a5b3dd3d3ebf280b2790859553896b551454"
SEAL = "5fe4c29b484eeffebefadcbf6e2b677059b2e8bd476c9caf72913c54b130c980"


def remove_import(raw, names):
    same(digest(raw), ORIGINAL)
    tree = ast.parse(raw)
    imports = [
        node
        for node in tree.body
        if isinstance(node, ast.Import) and ast.unparse(node) == "import pretend"
    ]
    require(len(imports) == 1, "unexpected imports")
    skip = imports[0]
    calls = {n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == "pretend"}
    untouched = {
        "test_get_config_var_does_not_log",
        "test_get_config_var_does_log",
        "test_linux_platforms_musllinux",
    }
    others = {
        n
        for fn in ast.walk(tree)
        if isinstance(fn, ast.FunctionDef) and fn.name in untouched
        for n in ast.walk(fn)
        if isinstance(n, ast.Name) and n.id == "pretend"
    }
    require(calls == others and len(calls) == 5, "unexpected dependency usage")
    require(
        len(names) == 4 and untouched.isdisjoint(n.split("::")[-1] for n in names),
        "affected selector",
    )
    tree.body.remove(skip)
    lines = raw.splitlines(keepends=True)
    require(lines[skip.lineno - 1] == b"import pretend\n", "nontrivial import")
    lines[skip.lineno - 1] = b"\n"
    result = b"".join(lines)
    same(
        ast.dump(tree, include_attributes=True),
        ast.dump(ast.parse(result), include_attributes=True),
    )
    return result


def selection():
    data, _, batch = score.sealed()
    task = score.read(score.EV / "controls.json")["tasks"]["F01"]
    prior = score.read(score.EV / "receipts.json")
    original = prior["upstream"]["F01"]["groups"]
    require(
        len(original) == 4
        and all(
            set(group) == {"parent", "reference", "adaptive"}
            and all(
                r["status"] == "dependency_missing" and r["missing"] == "pretend"
                for r in group.values()
            )
            for group in original.values()
        ),
        "not an unused-import check",
    )
    return data, batch, task, prior["submitted"]["F01"]["adaptive"], original


def collect(root, stored, execute):
    data, batch, task, expected, original = selection()
    one = dict(tickets={"F01": data["tickets"]["F01"]})
    files = score.reconstruct(one, batch, {"packaging": root}, False, None)["F01", "adaptive"]
    same(hashes(files), expected)
    spec = str(root) + "::" + task["parent"]
    plan = score.service.run.plan_for(spec, task["fixed"], PATH, [])
    tests = remove_import(plan.common[PATH], list(original))
    groups = {}
    for name, old in original.items():
        active = overlay(plan, name, plan.common | {PATH: tests})
        groups[name] = {}
        for label, source in (
            ("parent", plan.parent),
            ("reference", plan.reference),
            ("adaptive", plan.parent | files),
        ):
            row = score.native._probe(active, source) if execute else stored["groups"][name][label]
            same(row["source"], old[label]["source"])
            same(row["source"], fingerprint(hashes(source)))
            same(row["environment"], score.service.run.tests.environment(active))
            groups[name][label] = row
        print(name, [r.get("failed", r["status"]) for r in groups[name].values()], flush=True)
    return dict(
        batch=batch["seal"],
        initial=fingerprint(original),
        before=ORIGINAL,
        after=digest(tests),
        groups=groups,
    )


def check(saved):
    _, batch, _, _, original = selection()
    same(
        [saved["batch"], saved["before"], saved["initial"]],
        [batch["seal"], ORIGINAL, fingerprint(original)],
    )
    same(list(saved["groups"]), list(original))
    for name, items in saved["groups"].items():
        same(list(items), ["parent", "reference", "adaptive"])
        for mode, row in items.items():
            same(row["source"], original[name][mode]["source"])
            require(
                row["environment"] != original[name][mode]["environment"]
                and row["status"] == "completed"
                and row["total"] > 0
                and row["skipped"] == 0,
                "incomplete supplemental check",
            )
    return score.native.verdict(saved["groups"], "adaptive")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path)
    p.add_argument("--execute", action="store_true")
    p.add_argument("--record", action="store_true")
    args = p.parse_args()
    require(args.root or not (args.execute or args.record), "local history required")
    if args.record:
        require(args.execute and not FILE.exists(), "single initial recording")
        result = collect(args.root, None, True)
        print(check(result))
        save_new(FILE, result)
        print(fingerprint(result))
        return
    saved = score.read(FILE)
    same(fingerprint(saved), SEAL)
    if args.root:
        same(collect(args.root, saved, args.execute), saved)
    print("supplement", check(saved))


if __name__ == "__main__":
    main()
