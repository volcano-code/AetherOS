#!/usr/bin/env python3
"""Check the sealed independent B winner against the real boltons package.

The original upstream suite and newly written tests are separate collections.
This post-grading check cannot change blind scores or choose a new candidate.
"""

import argparse
import asyncio
from dataclasses import replace
import json
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import causal_search_study as trial  # noqa: E402
from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.history.admit_runner import fingerprint, hashes  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402
from aetheros.history.snapshot import digest  # noqa: E402
from aetheros.workbench import native_partition as native  # noqa: E402
from scripts.aetheros_causal_patches import checked_diff  # noqa: E402

TARGET = trial.EV / "package.json"
SEAL = "91768c63e53c651c3a05312dd8c287b6c05c7876c7337ed982f762737aa4dd0f"
CASE = "F04"
MODE = "adaptive"
FILE = "tests/test_r53_public_api.py"
UPSTREAM = "tests/test_statsutils.py"
REVISIONS = ("parent", "candidate", "reference")
HARNESS = """
import json
from pathlib import Path
import pytest
from boltons import statsutils

assert Path(statsutils.__file__).resolve() == Path(__file__).resolve().parents[1] / "boltons" / "statsutils.py"
rows, expected = json.loads(INPUTS)


@pytest.mark.parametrize("index", range(len(rows)))
def test_quantile(index):
    data, q, default = rows[index]
    sample = statsutils.Stats(data, default=default)
    try:
        value = ["value", sample.get_quantile(q)]
    except (ValueError, IndexError, TypeError) as exc:
        value = ["error", type(exc).__name__]
    # In Python False and 0 compare equal. Keep their types distinct.
    assert json.dumps(value, allow_nan=False) == json.dumps(expected[index], allow_nan=False)
"""


def tests(ctrl):
    require(len(ctrl["rows"]) == len(ctrl["after"]) == 13, "incomplete quantile panel")
    same(ctrl["public"] + ctrl["hidden"], list(range(13)))
    payload = json.dumps([ctrl["rows"], ctrl["after"]], allow_nan=False)
    return HARNESS.replace("INPUTS", repr(payload)).encode()


def inputs():
    data, plan = trial.inputs()
    batch, report, labels = (
        trial.read(trial.EV / (k + ".json")) for k in ("frozen", "report", "controls")
    )
    same(fingerprint(batch), "961bfdb3cbb258a4f6028d4095681d24fd120a667ad567b29a56d7817720a24e")
    same(trial.summarize(data, plan, batch, labels, report["observations"]), report)
    winners = [
        (k, n) for k, t in report["tasks"].items() for n, arm in t["arms"].items() if arm["passed"]
    ]
    same(winners, [(CASE, MODE)])
    record = batch["records"][CASE]
    winner = record["arms"][MODE]
    require(
        len(winner["attempts"]) == 1 and winner["attempts"][0]["origin"] == "written",
        "unexpected provenance",
    )
    return (
        data["tickets"][CASE],
        plan["order"][CASE],
        record,
        labels["tasks"][CASE],
        labels["controls"][CASE],
    )


def plans(root, ticket, order, record, task, ctrl):
    base = native.plan_for(str(root) + "::" + task["parent"], task["fixed"], UPSTREAM, [])
    client = trial.prior.long_agent.transport(trial.MODEL)
    _, _, files = asyncio.run(
        trial._run(CASE, ticket, order, {"boltons": root}, client, None, recorded=record)
    )
    delta = files[MODE]
    same(list(delta), [task["path"]])
    checked_diff(base.parent, delta, record["arms"][MODE])
    require(FILE not in base.common, "overlapping test files")
    common = {**base.common, FILE: tests(ctrl)}
    panel = replace(
        base,
        common=common,
        description=dict(base.description, suite=FILE, tests=fingerprint(hashes(common))),
    )
    files = {"parent": base.parent, "candidate": base.parent | delta, "reference": base.reference}
    return {"upstream": base, "package": panel}, files


def summarize(data, task, ctrl, record):
    same(data["record"], fingerprint(record))
    same(data["harness"], digest(tests(ctrl)))
    same(list(data["collections"]), ["upstream", "package"])
    runs = set()
    scores = {}
    for key, group in data["collections"].items():
        desc = group["plan"]
        same(desc["suite"], UPSTREAM if key == "upstream" else FILE)
        same([desc["parent_revision"], desc["revision"]], [task["parent"], task["fixed"]])
        plan = SimpleNamespace(description=desc, binding=fingerprint(desc))
        scores[key] = {}
        same(list(group["runs"]), list(REVISIONS))
        for version, row in group["runs"].items():
            same(row["collection"], group["runs"]["parent"]["collection"])
            source = data["sources"][version]
            if version != "candidate":
                same(source, desc["original" if version == "parent" else "comparison"])
            native.verify_receipt(plan, source, None, row)
            runs.add(row["run"])
            if key == "package":
                same(row["total"], len(ctrl["rows"]))
                same(
                    [n["name"] for n in row["nodes"]],
                    [FILE + "::test_quantile"] * len(ctrl["rows"]),
                )
            scores[key][version] = dict(total=row["total"], failed=row["failed_indices"])
    require(len(runs) == 6, "shared execution")
    return scores


def replay(root=None, *, execute=False, record=False):
    require(not execute or root, "missing local boltons history")
    require(not record or execute and not TARGET.exists(), "record only once")
    args = inputs()
    _, _, sealed, task, ctrl = args
    old = None if record else trial.read(TARGET)
    if old is not None:
        same(fingerprint(old), SEAL)
    if root:
        suites, files = plans(root, *args)
        sources = {k: fingerprint(hashes(v)) for k, v in files.items()}
        fresh = dict(
            record=fingerprint(sealed), harness=digest(tests(ctrl)), sources=sources, collections={}
        )
        if old is not None:
            same(sources, old["sources"])
        for k, plan in suites.items():
            if old is not None:
                same(plan.description, old["collections"][k]["plan"])
            if execute:
                checks = {v: native.run(plan, source, None) for v, source in files.items()}
                fresh["collections"][k] = dict(plan=plan.description, runs=checks)
        if execute:
            result = summarize(fresh, task, ctrl, sealed)
            if record:
                save_new(TARGET, fresh)
                old = fresh
            else:
                same(result, summarize(old, task, ctrl, sealed))
    return summarize(old, task, ctrl, sealed)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path)
    p.add_argument("--record", action="store_true")
    p.add_argument("--execute", action="store_true")
    a = p.parse_args()
    print(json.dumps(replay(a.root, execute=a.execute, record=a.record)))
