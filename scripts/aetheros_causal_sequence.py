#!/usr/bin/env python3
"""Exercise a reconstructed operand-level candidate on an already disclosed iterator."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history.admission import require, save_new  # noqa:E402
from aetheros.history.admit_runner import fingerprint, hashes  # noqa:E402
from aetheros.history.fourteen_score import same  # noqa:E402
from scripts import aetheros_causal_compat as tests  # noqa:E402

audit = tests.audit
from scripts import aetheros_causal_subtests as subtests  # noqa:E402

TARGET = tests.ROOT / "sequence.json"
SEAL = "3c09f72288e6afa96ed735a6fae6790b230d61e1cf0b0edac2277f347a4bb572"
KEY = "F08"

CHECKS = """
import more_itertools as mi
import more_itertools.more as source
from itertools import permutations,product
assert Path(source.__file__).resolve()==Path(__file__).resolve().parents[1]/'more_itertools'/'more.py'

@pytest.mark.parametrize('i', range(len(rows)))
def test_original_contract(i):
    seq,r,by=rows[i]
    actual=list(mi.derangements(iter(seq),r=r,by_index=by))
    assert json.dumps(['value',actual])==json.dumps(expected[i])

@pytest.mark.parametrize('n', range(5))
@pytest.mark.parametrize('shape', ['number','list','dict'])
@pytest.mark.parametrize('by', [True,False])
def test_distinct_positions(n,shape,by):
    for vals in product(range(2),repeat=n):
        data=[v if shape=='number' else [v] if shape=='list' else {'x':v} for v in vals]
        for r in [None,*range(n+2)]:
            wanted=[p for p in permutations(data,n if r is None else r)
                    if all(v!=(data[i] if by else i) for i,v in enumerate(p))]
            assert list(mi.derangements(iter(data),r=r,by_index=by))==wanted
"""


def run(root, old, execute):
    data, plan, batch = audit.inputs()
    entry = batch["records"][KEY]
    item = data["tickets"][KEY]
    repo, ticket = audit.prior.base.protocol.inputs({item["repo"]: root}, item)
    hit = tests.panel.old.hit(entry)
    first = entry["arms"]["adaptive"]
    require(not first["program"], "earlier submission")
    trace = audit.prior.Witness(
        audit.execution_context.spectrum if execute else None, old["calls"] if old else None
    )
    info, row, patch = asyncio.run(
        audit.agent.recover(
            repo,
            ticket,
            hit,
            first["attempts"],
            None,
            trace=trace,
            mode="rules",
            version="R5-03.5.2",
        )
    )
    require(patch and row["kind"] == "equality_index", "missing candidate")
    result = dict(
        baseline=fingerprint(first),
        diagnosis=info,
        attempt=row,
        calls=trace.close(),
        diff=patch["diff"],
        checks={},
    )
    labels = tests.panel.read(tests.ROOT / "controls.json")
    tests.panel.controls(data, plan, labels)
    q = labels["tasks"][KEY]
    base = tests.native.plan_for(
        str(root) + "::" + q["parent"], q["fixed"], "tests/test_more.py::DerangementsTests", []
    )
    spec = tests.inputs(base, labels["controls"][KEY], CHECKS)
    adapted = subtests.adapted()
    for name, target in (("ordinary", base), ("original", base), ("properties", spec)):
        group = {}
        for k, prog in dict(
            parent=base.parent, candidate=base.parent | patch["modules"], reference=base.reference
        ).items():
            runner = adapted if name == "original" else tests.native.tests
            if execute:
                raw = runner.run(target, prog)
                require(raw["exited"] and raw["cleaned"], "incomplete run")
                receipt = {
                    k: v
                    for k, v in raw.items()
                    if k not in ("run", "duration_ms", "exited", "cleaned")
                }
            else:
                receipt = old["checks"][name][k]
            same(receipt["source"], fingerprint(hashes(prog)))
            same(receipt["environment"], runner.environment(target))
            print(
                name,
                k,
                receipt["status"],
                receipt.get("total"),
                receipt.get("failed"),
                receipt.get("kind"),
                flush=True,
            )
            group[k] = receipt
        result["checks"][name] = group
    return result


def summary(data):
    same(fingerprint(data["diff"]), data["attempt"]["patch"])
    same(data["attempt"]["origin"], "rule")
    same(data["calls"][0]["observed"], data["attempt"]["observed"])
    same(list(data["checks"]), ["ordinary", "original", "properties"])
    report = {}
    for key, group in data["checks"].items():
        same(list(group), ["parent", "candidate", "reference"])
        for label, receipt in group.items():
            if key == "ordinary":
                same(receipt["source"], data["checks"]["original"][label]["source"])
                require(
                    receipt["status"] == "invalid_receipt"
                    and receipt["environment"] != data["checks"]["original"][label]["environment"],
                    "missing original anomaly",
                )
                continue
            require(
                receipt["status"] == "completed"
                and receipt["skipped"] == 0
                and receipt["total"] > 0,
                "partial suite",
            )
            same(receipt["source"], data["checks"]["original"][label]["source"])
        report[key] = tests.runner.verdict({key: group}, "candidate")
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path)
    p.add_argument("--execute", action="store_true")
    p.add_argument("--record", action="store_true")
    a = p.parse_args()
    require(not a.execute or a.root, "need local history")
    require(not a.record or a.execute and not TARGET.exists(), "record only once")
    saved = None if a.record else tests.panel.read(TARGET)
    if saved is not None:
        same(fingerprint(saved), SEAL)
    if a.root:
        new = run(a.root, saved, a.execute)
        if a.record:
            summary(new)
            save_new(TARGET, new)
            saved = new
        else:
            same(new, saved)
    print(json.dumps(summary(saved)))
