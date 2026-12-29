#!/usr/bin/env python3
"""Reproduce a set of disclosed R5-03 failures without rerunning the model."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import causal_holdout as first  # noqa: E402
from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.history.admit_runner import fingerprint  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402
from aetheros.history.snapshot import digest  # noqa: E402
from aetheros.workbench import atomic_edit, causal_search, execution_context, grounded_revision  # noqa: E402
from aetheros.workbench.edit_policy import EditError  # noqa: E402
from scripts import aetheros_causal_diagnostics as pilot  # noqa: E402

CASES = ["p17", "s04", "F05", "F07"]
TARGET = pilot.EV / "regressions.json"
SEAL = "5aa49052b05313ebeabc64e5267fe8e62a40fbd7308d2c7e4064b0d573ae8a93"
score = pilot.score
prior = pilot.prior


def regression_inputs():
    examples = pilot.cases()
    data = first.read(first.EV / "public.json")
    old = first.read(first.EV / "frozen.json")
    answers = first.read(first.EV / "controls.json")
    same(data["commitment"], fingerprint(answers))
    for k in ["F05", "F07"]:
        examples[k] = (
            data["tickets"][k],
            first.hit(old["records"][k]),
            answers["tasks"][k],
            answers["controls"][k],
        )
    return examples


def callback(record, example, roots):
    item, hit, task, _ = example
    repo, t = prior.base.protocol.inputs(roots, item)
    sources = atomic_edit.sources(repo, hit["sites"])
    p = causal_search.Profile(sources, hit["observations"], t.expected, t.issue)
    row = record["rows"][-1]
    suggestion = json.loads(row["turn"]["response"])[row["selected"]]
    same(suggestion["at"], row["at"])
    try:
        causal_search.fragments.compile_change(
            repo, hit["sites"], sources, p, row["at"], suggestion["expr"]
        )
    except EditError as e:
        require(e.code == "lost_callback", "unexpected callback diagnostic")
        return dict(error=e.code, original=row["patch"], request=fingerprint(suggestion))
    raise ValueError("pilot regression no longer blocked")


def validate(result, examples):
    same(list(result["cases"]), CASES)
    same(result["version"], causal_search.VERSION)
    report = {}
    for k, r in result["cases"].items():
        ticket, hit, task, ctrl = examples[k]
        same(r["hit"], fingerprint(hit))
        require(
            score.first.prior.blind_score.located(task, dict(choice=0, probes=[hit])),
            "wrong anchor",
        )
        it = iter(r["calls"])
        arm = r["arm"]
        score._arm("rules", arm, hit, ticket, it)
        require(next(it, None) is None, "unused public run")
        rows = arm["attempts"]
        for row in rows:
            require(row["origin"] == "rule" and row["turn"] is None, "unexpected model")
        verdict = score.first.confirmation.grade_arm(arm, True, ctrl, r["held"])
        if arm["program"]:
            same(rows[-1]["patch"], fingerprint(r["diff"]))
        else:
            same(r["diff"], None)
        report[k] = dict(status=verdict, runs=len(r["calls"]), held=len(r["held"] or []))
    row = prior.read(pilot.EV / "records.json")["records"]["s10"]["rows"][-1]
    proposal = json.loads(row["turn"]["response"])[row["selected"]]
    same(
        result["callback"],
        dict(error="lost_callback", original=row["patch"], request=fingerprint(proposal)),
    )
    return report


async def run(roots, examples, recorded=None, execute=False):
    result = dict(
        version=causal_search.VERSION,
        cases={},
        callback=callback(
            prior.read(pilot.EV / "records.json")["records"]["s10"], examples["s10"], roots
        ),
    )
    for k in CASES:
        item, hit, task, ctrl = examples[k]
        repo, ticket = prior.base.protocol.inputs(roots, item)
        prior_row = recorded["cases"][k] if recorded else None
        trace = prior.Witness(
            execution_context.spectrum if execute else None,
            prior_row["calls"] if prior_row else None,
        )
        rows, proposal = await causal_search.solve(
            repo, grounded_revision.ground(ticket, hit), hit, None, trace=trace, mode="rules"
        )
        arm = dict(attempts=rows, program=None, modules=None)
        data = dict(hit=fingerprint(hit), arm=arm, calls=trace.close(), held=None, diff=None)
        if proposal:
            code = execution_context.bundle(repo, hit, proposal["code"])
            arm.update(
                program=digest(code.encode()),
                modules={p: digest(blob) for p, blob in proposal["modules"].items()},
            )
            data.update(
                diff=proposal["diff"],
                held=pilot.oracle.observe(
                    code,
                    ctrl["driver"].replace("ENTRY", task["symbol"]),
                    [ctrl["rows"][i] for i in ctrl["hidden"]],
                )
                if execute
                else prior_row["held"],
            )
        result["cases"][k] = data
    if recorded is not None:
        same(recorded, result)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--roots", type=Path, nargs="+")
    p.add_argument("--execute", action="store_true")
    p.add_argument("--record", action="store_true")
    args = p.parse_args()
    require(not args.execute or args.roots, "missing parent repositories")
    require(
        not args.record or (args.execute and not TARGET.exists()), "require one fresh execution"
    )
    pilot.verify()
    examples = regression_inputs()
    data = None if args.record else prior.read(TARGET)
    if args.roots:
        data = asyncio.run(run({p.stem: p for p in args.roots}, examples, data, args.execute))
    report = validate(data, examples)
    same(fingerprint(data), SEAL)
    if args.record:
        save_new(TARGET, data)
    print(json.dumps(report))


if __name__ == "__main__":
    main()
