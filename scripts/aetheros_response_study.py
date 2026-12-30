"""Only public tickets and source snapshots enter the generation path."""

import argparse
import asyncio
from dataclasses import asdict
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import aetheros_response as engine
from scripts.aetheros_contrast_study import (
    read,
    write,
    require,
    fingerprint,
    digest,
    same,
    Repository,
    Witness,
    autopilot,
    long_agent,
    st,
    ROOT,
)

EV = st.EV.parent / "r5-10"
MODEL = st.MODEL


def dependencies(root):
    return {
        "tomli_w/" + name: (root / "tomli_w" / name).read_bytes()
        for name in ("__init__.py", "_writer.py")
    }


def dependency_hash(root):
    return {k: digest(v) for k, v in dependencies(root).items()}


def policy():
    paths = [
        Path(m.__file__)
        for m in (
            engine,
            engine.portfolio,
            engine.base.atomic_edit,
            engine.contrast,
            engine.base,
            engine.prior,
            engine.contrast.branch,
        )
    ] + [
        Path(__file__),
        Path(__file__).with_name("aetheros_response_score.py"),
        Path(__file__).with_name("aetheros_portfolio_score.py"),
    ]
    return dict(
        version=engine.VERSION,
        files={p.name: digest(p.read_bytes()) for p in paths},
        limit=engine.LIMIT,
        arms=list(engine.ARMS),
        tickets=fingerprint(read(EV / "tickets.json")),
        native="changed upstream methods + subtest tracking + humanize metadata + pinned offline tomli_w for packaging",
        ranking="first public pass; up to 6 rules vs first 4 rules and 2 model turns",
    )


def inputs(roots, item):
    require(
        set(item) == {"repo", "parent", "issue", "adapter", "expected", "inputs"},
        "unexpected ticket fields",
    )
    ticket = autopilot.Ticket(
        actual=[], **{k: v for k, v in item.items() if k not in ("repo", "parent")}
    )
    require(
        2 <= len(ticket.inputs) <= 8 and len(ticket.inputs) == len(ticket.expected),
        "invalid public reproduction",
    )
    repo = Repository.open(str(roots / (item["repo"] + ".git")) + "::" + item["parent"])
    return repo, ticket


async def case(roots, item, ask, prior=None, execute=False):
    repo, ticket = inputs(roots, item)
    trace = Witness(
        engine.prior.ctx.spectrum if prior is None or execute else None,
        prior["calls"] if prior else None,
    )
    probes, hit = engine.locate(repo, ticket, trace)
    info = {}
    arms = {}
    proposals = {}
    rows = []
    for arm in engine.ARMS:
        result = dict(choice=None, attempts=[], diff=None)
        if hit:
            turns, p, details = await engine.solve(
                repo, ticket, hit, ask if arm == "hybrid" else None, trace
            )
            if arm == "hybrid":
                rows = turns
                info = {
                    k: v for k, v in details.items() if k not in ("attempts", "choice", "probes")
                }
                info["actual"] = [o["value"] for o in hit["observations"]]
            result.update(choice=details["choice"], attempts=details["attempts"])
            if p:
                result["diff"] = p["diff"]
                proposals[arm] = (engine.prior.ctx.bundle(repo, hit, p["code"]), p["modules"])
        arms[arm] = result
    record = dict(probes=probes, info=info, rows=rows, arms=arms, calls=trace.close())
    if prior is not None:
        same(prior, record)
    return record, proposals


async def run(roots, out, root):
    plan = read(EV / "plan.json")
    same(plan["policy"], policy())
    model = engine.contrast.models.Profile(**plan["model"])
    client = long_agent.transport(model, root)
    out.mkdir(mode=0o700)
    async with client.session(model.arm) as (complete, session):
        ask = autopilot.requester(client, model.arm, complete)
        for key, item in read(EV / "tickets.json").items():
            print(key, flush=True)
            record, proposals = await case(roots, item, ask)
            write(out / (key + ".json"), record)
            print(
                "matched",
                bool(record["info"]),
                "runs",
                [len(v["attempts"]) for v in record["arms"].values()],
                "submitted",
                list(proposals),
                flush=True,
            )
    write(out / "session.json", session)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("op", choices=["register", "run"])
    parser.add_argument("--roots", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--answers", type=Path)
    parser.add_argument("--models", type=Path, default=ROOT)
    parser.add_argument("--coder", nargs=2)
    parser.add_argument("--deps", type=Path)
    args = parser.parse_args()
    if args.op == "register":
        model = engine.contrast.coder(args.models, *args.coder) if args.coder else MODEL
        long_agent.transport(model, args.models)._mounts(model.arm)
        write(
            EV / "plan.json",
            dict(
                policy=policy(),
                held=fingerprint(read(args.answers)),
                model=asdict(model),
                deps=dependency_hash(args.deps),
            ),
        )
    else:
        asyncio.run(run(args.roots, args.out, args.models))
