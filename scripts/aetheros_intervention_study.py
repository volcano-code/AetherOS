"""Paired offline generation and deterministic replay on the disclosed R5 development set."""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import aetheros_intervention as agent, aetheros_semantic_score as score
from aetheros.history.reliable_study import Witness
from aetheros.history.fourteen_score import same
from aetheros.history.admission import require

st = score.st
EV = st.EV.parent / "r5-07"
ARMS = ("rules", "model")


async def case(repo, ticket, hit, ask, prior=None, execute=False):
    witness = Witness(
        agent.ctx.spectrum if prior is None or execute else None, prior["calls"] if prior else None
    )
    rows, p, info = await agent.solve(repo, ticket, hit, ask, witness) if hit else ([], None, {})
    record = dict(rows=rows, info=info, calls=witness.close(), diff=p["diff"] if p else None)
    if prior is not None:
        same(record, prior)
    return record, p


async def generate(roots, out):
    client = st.prior.long_agent.transport(st.MODEL)
    client._mounts(st.MODEL.arm)
    out.mkdir(mode=0o700)
    for scope in st.POPULATIONS:
        async with client.session(st.MODEL.arm) as (complete, session):
            invoke = st.prior.autopilot.requester(client, st.MODEL.arm, complete)
            hits = st.locations(scope)
            for key, item in st.public(scope)["tickets"].items():
                print(scope, key, flush=True)
                repo, ticket = st.prior.base.protocol.inputs(roots, item)
                pair = {}
                for arm in ARMS:
                    record, _ = await case(
                        repo, ticket, hits[key], invoke if arm == "model" else None
                    )
                    pair[arm] = record
                    print(
                        arm,
                        len(record["info"].get("samples", [])),
                        [r["error"] for r in record["rows"]],
                        bool(record["diff"]),
                        flush=True,
                    )
                score.write(out / (scope + key + ".json"), pair)
        score.write(out / (scope + "-session.json"), session)


async def replay(roots, archive, execute):
    client = st.prior.long_agent.transport(st.MODEL)
    proposals = {}
    for scope in st.POPULATIONS:
        hits = st.locations(scope)
        for key, item in st.public(scope)["tickets"].items():
            repo, ticket = st.prior.base.protocol.inputs(roots, item)
            for arm in ARMS:
                record = archive["scopes"][scope]["tasks"][key][arm]
                turns = iter(row["turn"] for row in record["rows"])

                async def ask(prompt):
                    turn = next(turns)
                    return (*client.verify(prompt, turn, st.MODEL.arm), turn)

                _, p = await case(
                    repo, ticket, hits[key], ask if arm == "model" else None, record, execute
                )
                require(next(turns, None) is None, "extra model receipt")
                if p:
                    proposals[scope, key, arm] = (
                        agent.ctx.bundle(repo, hits[key], p["code"]),
                        p["modules"],
                    )
    return proposals


if __name__ == "__main__":
    roots = {p.stem: p for p in Path(sys.argv[1]).glob("*.git")}
    asyncio.run(generate(roots, Path(sys.argv[2])))
