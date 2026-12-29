#!/usr/bin/env python3
"""Measure whether a helper change or its incoming edge actually fixes the public call."""

import argparse
from difflib import unified_diff
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history.admission import require, save_new  # noqa:E402
from aetheros.history.admit_runner import fingerprint, hashes  # noqa:E402
from aetheros.history.fourteen_score import same  # noqa:E402
from aetheros.workbench import causal_link  # noqa:E402
from scripts import aetheros_causal_compat as compat  # noqa:E402

TARGET = compat.ROOT / "link.json"
SEAL = "adb0a939617bb56130eb5aaf2e9be18c409394acce1a9a03b0e2051a504e99dc"
KEY = "F09"
ARMS = ("parent", "helper", "caller", "both", "reference")

TRACE = """
import sys
from packaging import version
assert Path(version.__file__).resolve() == Path(__file__).resolve().parents[1] / 'packaging' / 'version.py'

@pytest.mark.parametrize('suffix',['a','b','rc'])
def test_path(suffix):
    history=[]
    def collect(frame, event, arg):
        if event == 'call' and frame.f_code is version._parse_pre_version.__code__:
            if frame.f_locals['letter']==suffix:
                history.append(frame.f_locals['number'])
    old=sys.getprofile()
    try:
        sys.setprofile(collect)
        version.Version('1.2'+suffix+'0')
        assert history==['0']
        history.clear()
        try:
            version.Version('1.2'+suffix)
        except version.InvalidVersion:
            assert not history
            pytest.fail('blocked')
        assert history==[None]
    finally:
        sys.setprofile(old)
"""

CONTROL = """
from packaging import version
assert Path(version.__file__).resolve() == Path(__file__).resolve().parents[1] / 'packaging' / 'version.py'

@pytest.mark.parametrize('suffix,normal',[
    ('',''), ('a0','a0'), ('a14','a14'), ('b1','b1'), ('b0002','b2'),
    ('c0','c0'), ('rc2','c2'), ('.post3','.post3'), ('.dev1','.dev1'),
    ('x',None), ('a?',None), ('rcx',None), ('a-1',None), ('ab',None)
])
def test_compat(suffix,normal):
    if normal is None:
        with pytest.raises(version.InvalidVersion):
            version.Version('1.2'+suffix)
    else:
        assert str(version.Version('1.2'+suffix))=='1.2'+normal
"""


def gather(root, stored, execute):
    data, _, batch = compat.audit.inputs()
    roots = {data["tickets"][KEY]["repo"]: root}
    _, files = compat.corrected(data, roots, execute)
    item = data["tickets"][KEY]
    repo, _ = compat.audit.prior.base.protocol.inputs(roots, item)
    path = compat.panel.old.hit(batch["records"][KEY])["sites"]["A"]["path"]
    same(list(files), [path])
    original = repo.files[path].decode()
    link = causal_link.follow(original, files[path].decode())
    diff = "".join(
        unified_diff(
            original.splitlines(True), link.both.splitlines(True), "a/" + path, "b/" + path
        )
    )
    result = dict(
        earlier=compat.SEAL,
        edge={k: getattr(link, k) for k in ("helper", "caller", "group", "line")},
        diff=diff,
        checks={},
    )
    # Only after the edit has been constructed do we open the comparison tests.
    labels = compat.panel.read(compat.ROOT / "controls.json")
    ctrl = labels["controls"][KEY]
    plans = compat.suites(root, KEY, labels["tasks"][KEY], ctrl)
    base = next(iter(plans.values()))
    for name, source in (("trace", TRACE), ("controls", CONTROL)):
        plans[name] = compat.inputs(base, dict(rows=[], after=[]), source)
    for key, plan in plans.items():
        require(plan.parent[path] == repo.files[path], "different parent snapshot")
        versions = dict(
            parent=plan.parent,
            helper=plan.parent | files,
            caller=plan.parent | {path: link.caller_only.encode()},
            both=plan.parent | {path: link.both.encode()},
            reference=plan.reference,
        )
        group = {}
        for arm, program in versions.items():
            receipt = compat.runner._probe(plan, program) if execute else stored["checks"][key][arm]
            same(receipt["source"], fingerprint(hashes(program)))
            same(receipt["environment"], compat.native.tests.environment(plan))
            group[arm] = receipt
        result["checks"][key] = group
        print(
            key,
            [
                (k, v["status"], v.get("total"), v.get("failed"), v.get("kind"))
                for k, v in group.items()
            ],
            flush=True,
        )
    return result


def summary(data):
    previous = compat.panel.read(compat.TARGET)
    same(fingerprint(previous), compat.SEAL)
    same(data["earlier"], compat.SEAL)
    earlier = previous["checks"][KEY]
    same(list(data["checks"]), [*earlier, "trace", "controls"])
    result = {}
    for title, group in data["checks"].items():
        same(list(group), list(ARMS))
        for name, value in group.items():
            require(
                value["status"] == "completed"
                and value["skipped"] == 0
                and 0 <= value["failed"] <= value["total"]
                and value["total"] > 0,
                "incomplete suite",
            )
            if title in earlier and name in ("parent", "helper", "reference"):
                same(value, earlier[title]["corrected" if name == "helper" else name])
        for field in ("suite", "environment", "total", "pytest", "image", "backend"):
            require(len({v[field] for v in group.values()}) == 1, "unpaired run")
        require(group["reference"]["failed"] == 0, "broken comparison")
        result[title] = [v["total"] - v["failed"] for v in group.values()]
    for name in ARMS:
        require(
            len({runs[name]["source"] for runs in data["checks"].values()}) == 1,
            "changed module between checks",
        )
    require(
        len({v["source"] for v in data["checks"]["trace"].values()}) == len(ARMS),
        "duplicate variants",
    )
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path)
    p.add_argument("--execute", action="store_true")
    p.add_argument("--record", action="store_true")
    a = p.parse_args()
    require(not a.execute or a.root, "need local history")
    require(not a.record or a.execute and not TARGET.exists(), "record only once")
    saved = None if a.record else compat.panel.read(TARGET)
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
