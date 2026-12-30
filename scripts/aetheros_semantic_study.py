"""Offline regression on disclosed locations; no held-out inputs during generation."""

import sys
import json
import asyncio
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import aetheros_semantic as agent
from aetheros.history import causal_study as st


async def run(root, out, agent=agent):
    roots = {p.stem: p for p in root.glob("*.git")}
    client = st.prior.long_agent.transport(st.MODEL)
    client._mounts(st.MODEL.arm)
    out.mkdir(mode=0o700)
    for scope in st.POPULATIONS:
        async with client.session(st.MODEL.arm) as (complete, session):
            invoke = st.prior.autopilot.requester(client, st.MODEL.arm, complete)
            hits = st.locations(scope)
            for key, item in st.public(scope)["tickets"].items():
                path = out / (scope + key + ".json")
                print(scope, key, flush=True)
                repo, ticket = st.prior.base.protocol.inputs(roots, item)
                hit = hits[key]

                async def ask(prompt):
                    answer, error, turn = await invoke(prompt)
                    print(key, error, turn["elapsed_ms"], flush=True)
                    return answer, error, turn

                rows, p, points = (
                    await agent.solve(repo, ticket, hit, ask) if hit else ([], None, {})
                )
                print("executed", sum(r["executed"] for r in rows), len(rows), bool(p), flush=True)
                with path.open("x") as f:
                    json.dump(dict(rows=rows, points=points, diff=p["diff"] if p else None), f)
        with (out / (scope + "-session.json")).open("x") as f:
            json.dump(session, f)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--choice", action="store_true")
    args = parser.parse_args()
    if args.choice:
        from scripts import aetheros_semantic_choice as agent
    asyncio.run(run(args.root, args.out, agent))
