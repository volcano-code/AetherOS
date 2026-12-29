#!/usr/bin/env python3
"""Disclosed sibling parser check with a second public ticket. No model calls."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import aetheros_causal_followup as audit  # noqa:E402
from aetheros.workbench import causal_translation as translate, execution_context  # noqa:E402
from aetheros.history import reliable_native as native  # noqa:E402
from aetheros.history.admit_runner import fingerprint, hashes  # noqa:E402
from aetheros.history.admission import require, save_new  # noqa:E402
from aetheros.history.fourteen_score import same  # noqa:E402

TARGET = audit.trial.EV / "siblings.json"
SEAL = "b9df8ba79d82fb45a0b73b0bcb4b01a44949edf1a6b939cbdf73ce4273b0c5e3"
prior = audit.prior
KEY = "F02"
OTHER = {
    "issue": (
        "For a source distribution archive, an invalid version in the sdist filename leaks "
        "InvalidVersion. Reject it with InvalidSdistFilename instead. Accept valid .tar.gz and "
        ".zip versions, keeping leading name components."
    ),
    "inputs": [
        ["foo-abc.tar.gz"],
        ["red-blue-1..2.zip"],
        ["bad-2x!.zip"],
        ["red-blue-3.2.tar.gz"],
        ["foo-1.zip"],
    ],
    "actual": [["error", "InvalidVersion"]] * 3
    + [["value", ["red-blue", "3.2"]], ["value", ["foo", "1"]]],
    "expected": [["error", "InvalidSdistFilename"]] * 3
    + [["value", ["red-blue", "3.2"]], ["value", ["foo", "1"]]],
    "adapter": """global Version, InvalidVersion, InvalidSdistFilename, canonicalize_name
class InvalidSdistFilename(ValueError):pass
class InvalidVersion(ValueError):pass
def Version(v):
    if not re.fullmatch("[0-9]+(?:[.][0-9]+)*",v):raise InvalidVersion(v)
    return v
canonicalize_name=lambda s:s.lower().replace("_","-")
name,version=ENTRY(x[0])
return [name,str(version)]""",
}


def locate(roots, old, execute):
    data, _, batch = audit.inputs()
    first = data["tickets"][KEY]
    repo, ticket = prior.base.protocol.inputs(roots, first)
    second = dict(first, **OTHER)
    _, other = prior.base.protocol.inputs(roots, second)
    trace = prior.Witness(
        execution_context.spectrum if execute else None, old["calls"] if old else None
    )
    point, enc = prior.locate(
        repo,
        other,
        prior.vector_index.VectorIndex() if not old else None,
        trace,
        old["encoder"] if old else None,
    )
    hits = [audit.trial.old.hit(batch["records"][KEY]), audit.trial.old.chosen(point)]
    require(all(hits), "not located")
    print("location", point["choice"], [h["sites"]["A"]["symbol"] for h in hits], flush=True)
    for t, h in zip([ticket, other], hits):
        parent = trace(execution_context.bundle(repo, h, {}), t.driver(h["sites"]["A"]), t.inputs)
        same(parent, h["observations"])
    record = dict(ticket=fingerprint(second), location=point, encoder=enc)
    return record, repo, [(ticket, hits[0]), (other, hits[1])], trace


def gather(root, old, execute):
    info, repo, tasks, trace = locate({"packaging": root}, old, execute)
    result = translate.siblings(repo, tasks, trace)
    require(result, "not a verified pair")
    changes = {k: p["modules"] for k, p in zip(("wheel", "sdist"), result["singles"])}
    changes["both"] = result["modules"]
    info.update(
        calls=trace.close(), diff=result["diff"], modules={k: hashes(v) for k, v in changes.items()}
    )
    # Read the changed upstream tests only after constructing the three variants.
    history = audit.trial.read(audit.trial.EV / "controls.json")["tasks"][KEY]
    info["native"] = (
        audit.causal_native.suites(root, history, changes) if execute else old["native"]
    )
    return info


def summary(data):
    earlier = audit.trial.read(audit.FILE)
    same(fingerprint(earlier), audit.SEAL)
    original = earlier["native"][KEY]["groups"]
    groups = data["native"]["groups"]
    same(data["native"]["problem"], None)
    same(list(groups), list(original))
    require(
        len(groups) == 2 and len(data["calls"]) == len(data["location"]["probes"]) + 4,
        "partial replay",
    )
    same(list(data["modules"]), ["wheel", "sdist", "both"])
    same(data["modules"]["wheel"], earlier["records"][KEY]["arms"][audit.ARM]["modules"])
    for title, arms in groups.items():
        same(list(arms), ["parent", "reference", "wheel", "sdist", "both"])
        for arm, prev in (("parent", "parent"), ("reference", "reference"), ("wheel", audit.ARM)):
            same(arms[arm], original[title][prev])
        require(len({r["source"] for r in arms.values()}) == 5, "identical source")
        for name, values in arms.items():
            require(
                values["status"] == "completed"
                and values["skipped"] == 0
                and 0 <= values["failed"] <= values["total"]
                and len({rows[name]["source"] for rows in groups.values()}) == 1,
                "incomplete suite",
            )
    return {arm: native.verdict(groups, arm) for arm in data["modules"]}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path)
    p.add_argument("--execute", action="store_true")
    p.add_argument("--record", action="store_true")
    a = p.parse_args()
    require(not a.execute or a.root, "need local history")
    require(not a.record or a.execute and not TARGET.exists(), "record only once")
    saved = None if a.record else audit.trial.read(TARGET)
    if saved is not None:
        same(fingerprint(saved), SEAL)
    if a.root:
        new = gather(a.root, saved, a.execute)
        if a.record:
            summary(new)
            save_new(TARGET, new)
            saved = new
        else:
            same(new, saved)
    print(json.dumps(summary(saved)))
