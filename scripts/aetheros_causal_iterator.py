#!/usr/bin/env python3
"""Recheck the opt-in bounded iterator preview on a previously disclosed failure."""

import argparse
import asyncio
from dataclasses import replace
import json
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import causal_holdout as panel, thirteen_oracle as observer  # noqa: E402
from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.history.admit_runner import fingerprint, hashes  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402
from aetheros.history.snapshot import digest  # noqa: E402
from aetheros.workbench import native_partition as native  # noqa: E402
from scripts import aetheros_causal_propose as app  # noqa: E402

EV = panel.EV.parent / "search/preview/iterator"
TARGET = EV / "checks.json"
SEAL = "c799019f955c210238a58f8696db38f187af607bfdf437a1de35a0b07b0f1021"


def literal(record, ticket):
    # The initial harness embedded reporter inputs as Python literals.
    # Preserve the miss so the changed observation can be distinguished
    # from a ranking change or a repair.
    before = panel.read(EV / "literal.json")
    same(fingerprint(before), "a0bb4a4a0b52a64307c4a363159f7b467591daa4e1dd9ec6d16b69880703ccae")
    same(before["binding"], dict(record["binding"], iterator="bounded-prefix.v1"))
    require(record["binding"]["iterator"] == app.causal_iterator.VERSION, "wrong adapter")
    same(before["encoder"]["cosines"], record["encoder"]["cosines"])
    match = panel.chosen(record["location"])
    original = before["location"]["probes"][0]
    same(original["sites"], match["sites"])
    same([o["value"] for o in original["observations"]], ticket.expected)
    same([o["value"] for o in match["observations"]], ticket.actual)
    require(
        not before["attempts"] and before["status"] == "not_reproduced", "missing literal failure"
    )
    return before


def inputs():
    task = panel.read(panel.EV / "public.json")["tickets"]["F07"]
    doc = panel.read(EV / "ticket.json")
    ticket = app.parse(doc)
    for key in ("issue", "inputs", "expected", "actual"):
        same(task[key], getattr(ticket, key))
    record = panel.read(EV / "evidence.json")
    same(record["binding"]["ticket"], fingerprint(doc))
    same(record["binding"]["revision"], task["parent"])
    require(
        record["session"] is None
        and record["binding"]["mode"] == "rules"
        and ticket.adapter == app.causal_iterator.PREFIX,
        "unexpected strategy",
    )
    top = record["attempts"][-1]
    require(
        record["status"] == "review"
        and top["status"] == "public_pass"
        and top["stage"] == "linked"
        and top["origin"] == "rule"
        and top["continued"] == record["attempts"][0]["patch"],
        "missing continuation",
    )
    delta = (EV / "proposal.patch").read_bytes()
    same(top["patch"], fingerprint(delta.decode()))
    same(record["patch"], digest(delta))
    labels = panel.read(panel.EV / "controls.json")
    same(fingerprint(labels), panel.read(panel.EV / "public.json")["commitment"])
    return ticket, record, labels["tasks"]["F07"], labels["controls"]["F07"]


def summarize(record, ctrl, data):
    same(fingerprint(record), data["preview"])
    expect = [ctrl["after"][i] for i in ctrl["hidden"]]
    got = data["held"]
    require(len(got) == len(expect), "missing held input")
    plan = SimpleNamespace(description=data["plan"], binding=fingerprint(data["plan"]))
    same(plan.binding, "9b34457a825bafa1ce4f0af2dcddea29aabe0691971f19a39567175135d2ae11")
    results = {}
    runs = data["runs"]
    same(list(runs), ["parent", "candidate", "reference"])
    require(len({v["run"] for v in runs.values()}) == 3, "reused test result")
    for key, row in runs.items():
        same(row["collection"], runs["parent"]["collection"])
        src = (
            plan.description[{"parent": "original", "reference": "comparison"}[key]]
            if key != "candidate"
            else row["source"]
        )
        native.verify_receipt(plan, src, None, row)
        results[key] = dict(total=row["total"], failed=row["failed_indices"])
    return dict(
        public_repaired=len(record["attempts"][-1]["feedback"]["repaired"]),
        public_total=len(ctrl["public"]),
        held_total=len(got),
        held_passed=sum(fingerprint(x) == fingerprint(y) for x, y in zip(got, expect, strict=True)),
        suite=results,
    )


def replay(root, execute=False, recording=False):
    require(not execute or root, "missing boltons Git history")
    require(not recording or execute and not TARGET.exists(), "require fresh execution")
    ticket, record, task, ctrl = inputs()
    before = literal(record, ticket)
    data = None if recording else panel.read(TARGET)
    if data is not None:
        same(fingerprint(data), SEAL)
    if root:
        spec = str(root) + "::" + task["parent"]
        repo = app.Repository.open(spec)
        same(repo.key, record["binding"]["repo"])
        driver = "from itertools import islice\nreturn list(islice(ENTRY(*x[:-1]), x[-1]))"
        asyncio.run(
            app.preview(
                repo,
                replace(ticket, adapter=driver),
                before["binding"],
                recorded=before,
                execute=execute,
            )
        )
        _, patch, modules = asyncio.run(
            app.preview(repo, ticket, record["binding"], recorded=record, execute=execute)
        )
        same(digest(patch), record["patch"])
        plan = native.plan_for(spec, task["fixed"], "tests/test_iterutils.py", [])
        if execute:
            site = panel.chosen(record["location"])["sites"]["A"]
            same(
                [site["path"], site["symbol"], site["start"]],
                [task["path"], task["qualified"], task["lines"][0]],
            )
            file = modules[site["path"]]
            program = "\n".join(file.decode().splitlines()[site["start"] - 1 : site["end"]])
            driver = ctrl["driver"].replace("ENTRY", task["symbol"])
            got = observer.observe(program, driver, [ctrl["rows"][i] for i in ctrl["hidden"]])
            fresh = dict(preview=fingerprint(record), plan=plan.description, held=got, runs={})
        for key, files in (
            ("parent", plan.parent),
            ("candidate", plan.parent | modules),
            ("reference", plan.reference),
        ):
            if data is not None:
                same(fingerprint(hashes(files)), data["runs"][key]["source"])
            if execute:
                fresh["runs"][key] = native.run(plan, files, None)
        if execute:
            result = summarize(record, ctrl, fresh)
            if recording:
                save_new(TARGET, fresh)
                data = fresh
            else:
                same(result, summarize(record, ctrl, data))
                same(fresh["held"], data["held"])
    return summarize(record, ctrl, data)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path)
    p.add_argument("--execute", action="store_true")
    p.add_argument("--record", action="store_true")
    a = p.parse_args()
    print(json.dumps(replay(a.root, a.execute, a.record)))
