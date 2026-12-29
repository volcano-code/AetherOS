#!/usr/bin/env python3
"""Audit eight development attempts and the additional callback counterexample.

With --replay-pilot use an archive of the named historical revision. Receipt
replay and new executions are separate. Neither path requests model tokens.
"""

import argparse
import asyncio
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from aetheros.history import causal_retry_score as score, thirteen_oracle as oracle  # noqa: E402
from aetheros.history.admission import require  # noqa: E402
from aetheros.history.admit_runner import fingerprint  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402
from aetheros.history.snapshot import digest  # noqa: E402
from aetheros.workbench import causal_search, execution_context, grounded_revision  # noqa: E402
from aetheros.workbench.local_repository import Repository  # noqa: E402

study = score.study.st
prior = study.prior
EV = study.EV / "search/pilot"
SEAL = "280abb5a65deae4bb52014438898c6b8d3063743a37a358b1b7fdaebc3313d6c"
DRIVER = """global lt,le,tee
from operator import lt,le
from itertools import tee
return is_sorted(iter(x[0]),key=lambda v:-v,reverse=x[1],strict=x[2])"""
ROWS = [
    [[3, 2, 1], False, True],
    [[1, 2, 3], False, True],
    [[1, 2, 3], True, True],
    [[1, 2, 2], False, False],
]


def cases():
    inputs = {}
    for tag, scope in [("p", "primary"), ("s", "extension")]:
        data, _, hits = study.inputs(scope)
        path = prior.EV / study.POPULATIONS[scope]
        answer = prior.read(path / "controls.json")
        same(fingerprint(answer), data["commitment"])
        for key, item in data["tickets"].items():
            inputs[tag + key[1:]] = (item, hits[key], answer["tasks"][key], answer["controls"][key])
    return inputs


def audit(document, inputs):
    rows = {}
    seen = set()
    for k, r in document["records"].items():
        ticket, hit, task, ctrl = inputs[k]
        same([r["key"], r["hit"]], [k, fingerprint(hit)])
        loc = dict(choice=0, probes=[hit])
        require(score.first.prior.blind_score.located(task, loc), "wrong pilot anchor")
        session = r["session"]
        key = session["session_sha256"]
        require(
            session["version"] == prior.VERSION
            and session["arm"] == study.MODEL.arm
            and session["removed"] is True
            and session["exited"] is True
            and score.first._sha(key)
            and key not in seen,
            "pilot session mismatch",
        )
        seen.add(key)
        arm = dict(attempts=r["rows"], program=r["program"], modules=r["modules"])
        for turn in score.study.turns(arm):
            score.first._receipt(turn)
        public = iter(r["calls"])
        score._arm("ordered", arm, hit, ticket, public)
        require(next(public, None) is None, "unused public receipt")
        require((r["patch"] is not None) == bool(r["program"]), "pilot patch missing")
        if r["patch"]:
            same(r["rows"][-1]["patch"], fingerprint(r["patch"]))
        verdict = score.first.confirmation.grade_arm(arm, True, ctrl, r["held"])
        rows[k] = score.case(arm, verdict)
    require(
        rows["s10"]["passed"] and rows["s10"]["origin"] == "written", "changed callback example"
    )
    parent, fixed, candidate = document["challenge"]
    same(parent, fixed)
    require(len(fixed) == len(ROWS), "missing counterexamples")
    bad = [
        i
        for i, (a, b) in enumerate(zip(fixed, candidate, strict=True))
        if fingerprint(a) != fingerprint(b)
    ]
    require(bad, "lost callback regression")
    return dict(
        metrics=score.metrics(list(rows.values())),
        passed=[k for k, r in rows.items() if r["passed"]],
        s10_errors=bad,
    )


def verify():
    doc = prior.read(EV / "records.json")
    same(fingerprint(doc), SEAL)
    return audit(doc, cases())


def challenge(roots, repo, hit, task, program):
    fixed = Repository.open(str(roots[task["repo"].split("/")[-1]]) + "::" + task["fixed"])
    (cite,) = (c for c, *_ in fixed.index if c["symbol"] == task["qualified"])
    return [
        oracle.observe(p, DRIVER, ROWS)
        for p in (repo.excerpt(hit["sites"]["A"]), fixed.excerpt(cite), program)
    ]


async def replay(roots, execute):
    doc = prior.read(EV / "records.json")
    inputs = cases()
    for key, sha in doc["sources"].items():
        same(digest((ROOT / f"aetheros/workbench/{key}.py").read_bytes()), sha)
    client = prior.long_agent.transport(study.MODEL)
    for k, row in doc["records"].items():
        item, hit, task, ctrl = inputs[k]
        repo, ticket = prior.base.protocol.inputs(roots, item)
        calls = iter(r["turn"] for r in row["rows"] if r["turn"])

        async def ask(prompt):
            turn = next(calls, None)
            require(turn is not None, "missing pilot model response")
            return (*client.verify(prompt, turn, study.MODEL.arm), turn)

        witness = prior.Witness(execution_context.spectrum if execute else None, row["calls"])
        rows, proposal = await causal_search.solve(
            repo, grounded_revision.ground(ticket, hit), hit, ask, trace=witness
        )
        witness.close()
        require(next(calls, None) is None, "unused model response")
        same(rows, row["rows"])
        same(proposal["diff"] if proposal else None, row["patch"])
        if not proposal:
            continue
        program = execution_context.bundle(repo, hit, proposal["code"])
        same(digest(program.encode()), row["program"])
        same({p: digest(blob) for p, blob in proposal["modules"].items()}, row["modules"])
        if execute:
            observed = oracle.observe(
                program,
                ctrl["driver"].replace("ENTRY", task["symbol"]),
                [ctrl["rows"][i] for i in ctrl["hidden"]],
            )
            same(observed, row["held"])
            if k == "s10":
                same(challenge(roots, repo, hit, task, program), doc["challenge"])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--replay-pilot", type=Path, nargs="+", metavar="LOCAL_GIT")
    p.add_argument("--execute", action="store_true")
    a = p.parse_args()
    out = verify()
    if a.replay_pilot:
        asyncio.run(replay({p.stem: p for p in a.replay_pilot}, a.execute))
    else:
        require(not a.execute, "--execute needs --replay-pilot")
    print(json.dumps(out))


if __name__ == "__main__":
    main()
