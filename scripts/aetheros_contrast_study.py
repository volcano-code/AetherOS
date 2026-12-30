"""Public side only. Freeze inputs and model pins, then run a single pass per arm."""

import argparse
import asyncio
from dataclasses import asdict
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import aetheros_contrast as agent
from scripts.aetheros_semantic_score import read, write, st, same, digest, fingerprint, require
from aetheros.history.reliable_study import Witness
from aetheros.workbench import long_agent, autopilot
from aetheros.workbench.local_repository import Repository

EV = st.EV.parent / "r5-08"
ROOT = agent.models.eleven_model.local.ROOT


def policy():
    return dict(
        version=agent.VERSION,
        files={
            p.name: digest(p.read_bytes())
            for p in map(
                Path,
                [
                    __file__,
                    agent.__file__,
                    agent.prior.__file__,
                    agent.base.__file__,
                    agent.branch.__file__,
                ],
            )
        },
        tickets=fingerprint(read(EV / "tickets.json")),
        budget=1,
    )


def register(root, answers, extra=None):
    models = list(agent.models.BASELINES)
    if extra:
        models.append(agent.coder(root, *extra))
    for m in models:
        long_agent.transport(m, root)._mounts(m.arm)
    return dict(
        policy=policy(),
        models=[asdict(m) for m in models],
        held=fingerprint(answers),
        coder="registered" if extra else "unavailable",
    )


def load(roots, item):
    repo = Repository.open(str(roots / (item["repo"] + ".git")) + "::" + item["parent"])
    (cite,) = [
        c for c, *_ in repo.index if c["path"] == item["path"] and c["symbol"] == item["symbol"]
    ]
    ticket = autopilot.Ticket(
        **{k: item[k] for k in ("issue", "inputs", "actual", "expected", "adapter")}
    )
    return repo, ticket, dict(sites={"A": cite})


def prepare(repo, ticket, hit, trace):
    cite = hit["sites"]["A"]
    observations = trace(agent.prior.ctx.bundle(repo, hit, {}), ticket.driver(cite), ticket.inputs)
    require(
        agent.base.search.previous._confirmed(observations, len(ticket.inputs)), "missing baseline"
    )
    same([v["value"] for v in observations], ticket.actual)
    hit["observations"] = observations
    return agent.prepare(repo, ticket, hit, trace)


async def run(roots, out, root):
    plan = read(EV / "plan.json")
    same(plan["policy"], policy())
    out.mkdir(mode=0o700)
    jobs = {}
    for key, item in read(EV / "tickets.json").items():
        print("prepare", key, flush=True)
        repo, ticket, hit = load(roots, item)
        trace = Witness(agent.prior.ctx.spectrum)
        info = prepare(repo, ticket, hit, trace)
        record = dict(info=info, calls=trace.close())
        scorefile = out / (key + ".json")
        write(scorefile, record)
        jobs[key] = (repo, ticket, hit, info)

    async def batch(arm, ask):
        for key, job in jobs.items():
            trace = Witness(agent.prior.ctx.spectrum)
            rows, p = await agent.decide(*job, ask, trace)
            write(
                out / (arm + "-" + key + ".json"),
                dict(rows=rows, calls=trace.close(), diff=p["diff"] if p else None),
            )
            print(arm, key, [r["error"] for r in rows], flush=True)

    await batch("rules", None)
    for data in plan["models"]:
        profile = agent.models.Profile(**data)
        client = long_agent.transport(profile, root)
        async with client.session(profile.arm) as (complete, session):
            await batch(profile.arm, autopilot.requester(client, profile.arm, complete))
        write(out / (profile.arm + "-session.json"), session)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("op", choices=["register", "run"])
    p.add_argument("--roots", type=Path)
    p.add_argument("--models", type=Path, default=ROOT)
    p.add_argument("--coder", nargs=2, metavar=("NAME", "SHA256"))
    p.add_argument("--answers", type=Path)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    if args.op == "register":
        write(EV / "plan.json", register(args.models, read(args.answers), args.coder))
    else:
        asyncio.run(run(args.roots, args.out, args.models))
