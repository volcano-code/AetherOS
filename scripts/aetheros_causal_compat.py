#!/usr/bin/env python3
"""Disclosed B regressions against the original packages under explicit test overlays."""

import argparse
import ast
import asyncio
from dataclasses import replace
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import reliable_native as runner  # noqa: E402
from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.history.admit_runner import fingerprint, hashes  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402
from aetheros.history.snapshot import digest  # noqa: E402
from aetheros.workbench import native_partition as native  # noqa: E402
from scripts import aetheros_causal_followup as audit  # noqa: E402

panel = audit.trial
ROOT = panel.EV
TARGET = ROOT / "compat.json"
SEAL = "b214557da602489f8afab20dfb7585d7dd2e3f427e8ceee74e56174cf53e0c53"
CORRECTED = "c1e73291be34dfb2f04d21e64efce61e9a46861fb72a0f24e0aa2da1e194ac18"

# The OS remains Linux. Switch one runtime flag and use the actual wrappers.
STREAM = """
from io import BytesIO
from click import _compat as c
assert Path(c.__file__).resolve() == Path(__file__).resolve().parents[1] / 'src' / 'click' / '_compat.py'

@pytest.mark.parametrize('index', range(len(rows)))
def test_classification(index,monkeypatch):
    win, origin, depth=rows[index]
    monkeypatch.setattr(c, 'WIN', win)
    stream=type('Output', (BytesIO,), {'__module__':origin})()
    for i in range(depth):
        stream=c._FixupStream(stream) if i%2==0 else c._NonClosingTextIOWrapper(stream,'utf-8','strict')
    assert c._is_jupyter_kernel_output(stream) is expected[index][1]
"""

NUMBER = """
from packaging import version
assert Path(version.__file__).resolve() == Path(__file__).resolve().parents[1] / 'packaging' / 'version.py'

@pytest.mark.parametrize('index', range(len(rows)))
def test_number(index):
    got = version._parse_pre_version(*rows[index])
    assert json.dumps(got) == json.dumps(expected[index][1])
"""

PUBLIC = """
from packaging import version
assert Path(version.__file__).resolve() == Path(__file__).resolve().parents[1] / 'packaging' / 'version.py'

@pytest.mark.parametrize('suffix',['a','b','rc'])
def test_end_to_end(suffix):
    assert version.Version('1.2'+suffix) == version.Version('1.2'+suffix+'0')
"""


def overlay(base, suite, common):
    return replace(
        base,
        common=common,
        description=dict(base.description, suite=suite, tests=fingerprint(hashes(common))),
    )


def inputs(base, ctrl, driver):
    path = "tests/test_r53_supplement.py"
    require(path not in base.common, "unexpected test collision")
    rows = json.dumps([ctrl["rows"], ctrl["after"]], allow_nan=False)
    source = (
        "import pytest, json\nfrom pathlib import Path\nrows, expected=json.loads("
        + repr(rows)
        + ")\n"
        + driver
    )
    return overlay(base, path, {**base.common, path: source.encode()})


def without_unused_dependency(raw, targets):
    """Keep each selected method, including parameters. Never substitute a fake package."""
    tree = ast.parse(raw)
    skip = [
        n for n in tree.body if isinstance(n, ast.Import) and ast.unparse(n) == "import pretend"
    ]
    require(len(skip) == 1 and skip[0].lineno == skip[0].end_lineno, "unexpected dependencies")
    methods = {
        c.name + "::" + n.name: n
        for c in tree.body
        if isinstance(c, ast.ClassDef)
        for n in c.body
        if isinstance(n, ast.FunctionDef)
    }
    require(targets and all(t in methods for t in targets), "missing original method")
    users = {
        k
        for k, v in methods.items()
        if any(isinstance(n, ast.Name) and n.id == "pretend" for n in ast.walk(v))
    }
    require(
        users == {"TestVersion::test_compare_other"} and users.isdisjoint(targets),
        "required by selected test",
    )
    tree.body.remove(skip[0])
    lines = raw.splitlines(keepends=True)
    lines[skip[0].lineno - 1] = b"\n"
    result = b"".join(lines)
    same(
        ast.dump(tree, include_attributes=True),
        ast.dump(ast.parse(result), include_attributes=True),
    )
    return result


def suites(root, key, task, ctrl):
    parent = task["parent"]
    fixed = task["fixed"]
    spec = str(root) + "::"
    if key == "F03":
        suite = "tests/test_compat.py"
        before = native.plan_for(spec + parent, parent, suite, [])
        ref = native.plan_for(spec + fixed, fixed, suite, [])
        # Retain the reference test file and config for every revision.
        old, new = (p.common["setup.cfg"] for p in (before, ref))
        addition = b"[mypy-colorama.*]\nignore_missing_imports = True\n\n"
        require(
            new.count(addition) == 1 and new.replace(addition, b"") == old, "changed runtime config"
        )
        same(
            hashes(before.common | {p: ref.common[p] for p in (suite, "setup.cfg")}),
            hashes(ref.common),
        )
        plan = replace(
            ref,
            parent=before.parent,
            description=dict(
                ref.description,
                repo=before.description["repo"],
                parent_revision=parent,
                original=before.description["original"],
            ),
        )
        return {"original_test": plan, "simulated_flag": inputs(plan, ctrl, STREAM)}
    path = "tests/test_version.py"
    plan = native.plan_for(spec + parent, fixed, path, [])
    names = runner.changed(
        plan.common | {path: native.plan_for(spec + parent, parent, path, []).common[path]},
        plan.common,
    )
    same(
        names,
        [
            "tests/test_version.py::TestVersion::test_invalid_versions",
            "tests/test_version.py::TestVersion::test_normalized_versions",
            "tests/test_version.py::TestSpecifier::test_specifiers_normalized",
        ],
    )
    tests = without_unused_dependency(plan.common[path], [n.partition("::")[2] for n in names])
    groups = {name: overlay(plan, name, plan.common | {path: tests}) for name in names}
    groups.update(helper=inputs(plan, ctrl, NUMBER), public=inputs(plan, ctrl, PUBLIC))
    return groups


def corrected(data, roots, execute):
    ticket = audit.preview.parse(panel.read(ROOT / "preview/number/ticket.json"))
    record = panel.read(ROOT / "preview/number/corrected.json")
    same(fingerprint(record), CORRECTED)
    item = data["tickets"]["F09"]
    same(
        [ticket.issue, ticket.inputs, ticket.actual, ticket.expected],
        [item[n] for n in ("issue", "inputs", "actual", "expected")],
    )
    repo, _ = audit.prior.base.protocol.inputs(roots, item)
    _, patch, files = asyncio.run(
        audit.preview.preview(repo, ticket, record["binding"], recorded=record, execute=execute)
    )
    same(digest(patch), record["patch"])
    last = record["attempts"][-1]
    same([last["kind"], last["origin"], last["status"]], ["numeric_default", "rule", "public_pass"])
    require(len(last["anchors"]) == 2 and last["anchors"][0] != last["anchors"][1], "single edit")
    return patch.decode(), files


def gather(roots, stored, execute):
    data, plan, batch = audit.inputs()
    more = panel.read(audit.FILE)
    same(fingerprint(more), audit.SEAL)
    labels = panel.read(ROOT / "controls.json")
    panel.controls(data, plan, labels)
    result = {"fixed": CORRECTED, "before": audit.SEAL, "checks": {}}
    for key in ("F03", "F09"):
        item = data["tickets"][key]
        entry = batch["records"][key]
        repo, ticket = audit.prior.base.protocol.inputs(roots, item)
        hit = panel.old.hit(entry)
        before = more["records"][key]
        tape = audit.prior.Witness(None, before["calls"])
        _, _, p = asyncio.run(
            audit.agent.recover(
                repo,
                ticket,
                hit,
                entry["arms"]["adaptive"]["attempts"],
                None,
                mode="rules",
                version=audit.agent.INITIAL,
                trace=tape,
            )
        )
        same(tape.close(), before["calls"])
        same(p["diff"], before["diff"])
        variants = {"candidate": p["modules"]}
        if key == "F09":
            result["diff"], variants["corrected"] = corrected(data, roots, execute)
        task = labels["tasks"][key]
        groups = suites(roots[item["repo"]], key, task, labels["controls"][key])
        result["checks"][key] = {}
        for title, g in groups.items():
            programs = {
                "parent": g.parent,
                "reference": g.reference,
                **{n: g.parent | m for n, m in variants.items()},
            }
            outcomes = {}
            for name, files in programs.items():
                r = runner._probe(g, files) if execute else stored["checks"][key][title][name]
                same(r["source"], fingerprint(hashes(files)))
                same(r["environment"], native.tests.environment(g))
                outcomes[name] = r
            result["checks"][key][title] = outcomes
            print(
                key,
                title,
                [(n, r["status"], r.get("total"), r.get("failed")) for n, r in outcomes.items()],
                flush=True,
            )
    return result


def summary(data):
    same([data["fixed"], data["before"]], [CORRECTED, audit.SEAL])
    record = panel.read(ROOT / "preview/number/corrected.json")
    same(fingerprint(record), CORRECTED)
    same(digest(data["diff"].encode()), record["patch"])
    same(list(data["checks"]), ["F03", "F09"])
    report = {}
    for k, groups in data["checks"].items():
        for title, entries in groups.items():
            keys = ["parent", "reference", "candidate"] + (["corrected"] if k == "F09" else [])
            same(list(entries), keys)
            require(len({v["environment"] for v in entries.values()}) == 1, "mixed environments")
            report[title] = runner.verdict({title: entries}, keys[-1])
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--roots", nargs="+", type=Path)
    p.add_argument("--execute", action="store_true")
    p.add_argument("--record", action="store_true")
    a = p.parse_args()
    require(not a.execute or a.roots, "need local history")
    require(not a.record or a.execute and not TARGET.exists(), "record only once")
    saved = None if a.record else panel.read(TARGET)
    if saved is not None:
        same(fingerprint(saved), SEAL)
    if a.roots:
        new = gather({root.stem: root for root in a.roots}, saved, a.execute)
        if a.record:
            summary(new)
            save_new(TARGET, new)
            saved = new
        else:
            same(new, saved)
    print(json.dumps(summary(saved)))
