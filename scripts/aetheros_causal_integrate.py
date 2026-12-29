#!/usr/bin/env python3
"""Check the three disclosed review candidates through their original packages.

Run after scoring. The original test files, the re-used inputs, and new
metamorphic checks have separate receipts and no influence on submission.
"""

import argparse
from dataclasses import replace
import json
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.history.admit_runner import fingerprint, hashes  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402
from aetheros.history.snapshot import digest  # noqa: E402
from aetheros.workbench import native_partition as native, native_snapshot  # noqa: E402
from aetheros.workbench.local_repository import Repository  # noqa: E402
from scripts import aetheros_causal_refine as review  # noqa: E402
from scripts.aetheros_causal_patches import checked_diff  # noqa: E402

PATH = review.ROOT / "packages.json"
SEAL = "c121f90cc8c4e997dfdb6f5bea19a7d9b2c670c97f184e57aab626d9e1626099"
LEGACY_COLLECTOR = "1f9985e5a87c03c41d14a01392bdb0a094d08f3735ddf6fb844cf08b19d26997"
FILE = "tests/test_r53_package.py"
UPSTREAM = {"F01": "tests/test_statsutils.py", "F04": None, "F08": "tests/test_utils.py"}
REVISIONS = ("parent", "candidate", "reference")
ARM = "adaptive_plus"
PREAMBLE = """
import json
from pathlib import Path
import pytest
ROOT=Path(__file__).resolve().parents[1]
"""
INPUTS = """
rows, expected = json.loads(DATA)


@pytest.mark.parametrize("i", range(len(rows)))
def test_examples(i):
    try:
        actual = ["value", observe(*rows[i])]
    except Exception as exc:
        actual = ["error", type(exc).__name__]
    assert json.dumps(actual, sort_keys=True) == json.dumps(expected[i], sort_keys=True)
"""
BODIES = {
    "F01": """
from boltons import statsutils
assert Path(statsutils.__file__).resolve()==ROOT/"boltons"/"statsutils.py"


def observe(data, proportion):
    stats=statsutils.Stats(data)
    attr=statsutils.Stats.count.internal_name
    _=stats.count
    before=hasattr(stats,attr)
    stats.trim_relative(proportion)
    cleared=int(before and not hasattr(stats,attr))
    assert stats.count==len(stats.data)
    return [stats.data,cleared]
""",
    "F04": """
import math
from boltons import listutils
assert Path(listutils.__file__).resolve()==ROOT/"boltons"/"listutils.py"


def observe(chunks, limit, index):
    seq=listutils.BarrelList()
    seq.lists=[list(a) for a in chunks]
    seq._size_factor=limit/math.log(len(seq)+2,2)
    assert seq._cur_size_limit==limit
    before=list(seq)
    changed=seq._balance_list(index)
    assert list(seq)==before
    return [changed,seq.lists]
""",
    "F08": """
from packaging import utils, version
assert Path(utils.__file__).resolve()==ROOT/"packaging"/"utils.py"
assert Path(version.__file__).resolve()==ROOT/"packaging"/"version.py"


def observe(parsed, text):
    return utils.canonicalize_version(version.Version(text) if parsed else text)
""",
}
INVARIANTS = {
    "F01": """
@pytest.mark.parametrize("n",[0,1,2,5,11,20])
def test_invariant(n):
    values=list(reversed(range(n)))
    for x in (0, 0.125, 0.25, 0.49999999999999994):
        trim=int(n*x)
        expected=sorted(values)[trim:-trim] if trim else values
        assert observe(values,x)==[expected,int(bool(trim))]
    for x in (-1, -0.01, 0.5, 0.50001, 1, 2):
        stats=statsutils.Stats(values)
        with pytest.raises(ValueError):
            stats.trim_relative(x)
        assert stats.data==values
""",
    "F04": """
@pytest.mark.parametrize("size",[0,1,13,1000,30000])
def test_invariant(size):
    values=list(range(size))
    seq=listutils.BarrelList(values)
    for index in (size//2, 0, 1):
        seq.insert(index, -1)
        values.insert(index, -1)
        assert list(seq)==values
        assert len(seq)==len(values)
    if size>=30000:
        assert len(seq.lists)>1
""",
    "F08": """
@pytest.mark.parametrize("suffix",["","rc2",".post1",".dev5","a1.post2.dev3","+local.1"])
def test_invariant(suffix):
    for prefix in ("0.0", "2.10.0", "4!1.1.0.0"):
        raw=prefix+suffix
        first=observe(False,raw)
        assert observe(True,raw)==first
        assert observe(False,first)==first
        assert version.Version(raw)==version.Version(first)
""",
}


def harness(key, ctrl, kind):
    body = PREAMBLE + BODIES[key]
    if kind == "examples":
        data = json.dumps([ctrl["rows"], ctrl["after"]], allow_nan=False)
        return (body + INPUTS.replace("DATA", repr(data))).encode()
    require(kind == "invariant", "wrong collection")
    return (body + INVARIANTS[key]).encode()


def inputs():
    ledger, report = (review.panel.read(p) for p in (review.PUBLIC, review.CHECKS))
    same(fingerprint([ledger, report]), review.SEAL)
    data, _, _, previous = review.source()
    group = review.validate(data, previous, ledger)
    labels = review.answers()
    same(
        review.score(ledger, group, labels, report["observations"], report["native"]["results"]),
        report,
    )
    same([k for k, trials in report["tasks"].items() if trials[ARM]["passed"]], list(UPSTREAM))
    return ledger, labels, group


def plans(roots, key, task, ctrl, entry, delta):
    path = task["path"]
    root = roots[task["repo"].split("/")[-1]]
    spec = str(root) + "::" + task["parent"]
    base = None
    if UPSTREAM[key]:
        base = native.plan_for(spec, task["fixed"], UPSTREAM[key], [])
    else:
        # This old revision has no test files. Stage just its real package
        # with the same independent executor as the two upstream collections.
        parent, ref = (Repository.open(str(root) + "::" + task[k]) for k in ("parent", "fixed"))

        def snapshot(repo):
            return {p: b for p, b in repo.files.items() if p.startswith("boltons/")}

        a, b = snapshot(parent), snapshot(ref)
        desc = dict(
            repo=parent.key,
            reference=ref.key,
            parent_revision=parent.revision,
            revision=ref.revision,
            original=fingerprint(hashes(a)),
            comparison=fingerprint(hashes(b)),
            entries={},
            dependencies=[],
            dependency_digest=fingerprint({}),
        )
        base = native_snapshot.Plan(a, b, {}, {}, {}, desc)
    same(list(delta), [path])
    checked_diff(base.parent, delta, entry["arms"][ARM])
    sources = dict(parent=base.parent, candidate=base.parent | delta, reference=base.reference)
    jobs = {}
    for kind in ("examples", "invariant"):
        tests = {FILE: harness(key, ctrl, kind)}
        jobs[kind] = replace(
            base,
            common=tests,
            description=dict(
                base.description,
                suite=FILE,
                tests=fingerprint(hashes(tests)),
                config=[],
                fixtures=0,
                catalogs=0,
            ),
        )
    if key == "F01":
        # The sole hook filters *_pyN.py files, and its signature fails
        # collection on the installed pytest. Retain the original test file
        # and config. Label this compatibility run separately in the receipt.
        common = dict(base.common)
        same(digest(common.pop("tests/conftest.py")), LEGACY_COLLECTOR)
        base = replace(
            base,
            common=common,
            description=dict(
                base.description,
                excluded_version_filter=LEGACY_COLLECTOR,
                tests=fingerprint(hashes(common)),
            ),
        )
    if UPSTREAM[key]:
        jobs["upstream"] = base
    return jobs, sources


def summary(package, task, ctrl, key, runs):
    results = {}
    same(list(package["sources"]), list(REVISIONS))
    same(
        list(package["suites"]), ["examples", "invariant"] + (["upstream"] if UPSTREAM[key] else [])
    )
    for kind, part in package["suites"].items():
        desc = part["plan"]
        same([desc["parent_revision"], desc["revision"]], [task["parent"], task["fixed"]])
        same(desc["suite"], UPSTREAM[key] if kind == "upstream" else FILE)
        same(
            desc.get("excluded_version_filter"),
            LEGACY_COLLECTOR if key == "F01" and kind == "upstream" else None,
        )
        if kind != "upstream":
            same(desc["tests"], fingerprint({FILE: digest(harness(key, ctrl, kind))}))
        plan = SimpleNamespace(description=desc, binding=fingerprint(desc))
        same(list(part["runs"]), list(REVISIONS))
        results[kind] = {}
        for name, row in part["runs"].items():
            source = package["sources"][name]
            if name != "candidate":
                same(source, desc["original" if name == "parent" else "comparison"])
            same(row["collection"], part["runs"]["parent"]["collection"])
            native.verify_receipt(plan, source, None, row)
            require(row["run"] not in runs, "reused execution")
            runs.add(row["run"])
            if kind != "upstream":
                expected = len(ctrl["rows"]) if kind == "examples" else 5 if key == "F04" else 6
                same(row["total"], expected)
                same([n["name"] for n in row["nodes"]], [FILE + "::test_" + kind] * expected)
            results[kind][name] = [row["total"], row["failed_indices"]]
    return results


def replay(roots, *, execute=False, record=False):
    require(not execute or roots, "missing local history")
    require(not record or execute and not PATH.exists(), "write once after execution")
    ledger, labels, group = inputs()
    saved = None if record else review.panel.read(PATH)
    if not record:
        same(fingerprint(saved), SEAL)
        same(list(saved), list(UPSTREAM))
    if roots:
        _, _, files = review.reconstruct(roots, recorded=ledger)
        same(hashes(files["F04", "rules_plus"]), hashes(files["F04", ARM]))
    fresh = {}
    totals = {}
    runs = set()
    for key in UPSTREAM:
        task, ctrl = labels["tasks"][key], labels["controls"][key]
        if roots:
            entry = group["records"][key]
            jobs, sources = plans(roots, key, task, ctrl, entry, files[key, ARM])
            item = dict(sources={k: fingerprint(hashes(s)) for k, s in sources.items()}, suites={})
            if not record:
                same(item["sources"], saved[key]["sources"])
            for kind, job in jobs.items():
                if not record:
                    same(job.description, saved[key]["suites"][kind]["plan"])
                if execute:
                    print(key, kind, flush=True)
                    receipts = {v: native.run(job, src, None) for v, src in sources.items()}
                    item["suites"][kind] = dict(plan=job.description, runs=receipts)
            if execute:
                fresh[key] = item
                results = summary(item, task, ctrl, key, runs)
        if not record:
            totals[key] = summary(saved[key], task, ctrl, key, runs)
            if execute:
                same(totals[key], results)
        else:
            totals[key] = results
    if record:
        save_new(PATH, fresh)
        print("package binding", fingerprint(fresh))
    return totals


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--roots", nargs="+", type=Path)
    cli.add_argument("--execute", action="store_true")
    cli.add_argument("--record", action="store_true")
    args = cli.parse_args()
    roots = {p.stem: p for p in args.roots or []}
    print(json.dumps(replay(roots, execute=args.execute, record=args.record)))
