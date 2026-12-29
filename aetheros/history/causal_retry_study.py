"""R5-03.2. Public-only paired interventions following a shared first draft."""

from collections import Counter

from aetheros.workbench import (
    causal_actions,
    causal_retry as agent,
    execution_context,
    grounded_revision,
)
from . import causal_study as st
from .admission import require, save_new
from .admit_runner import fingerprint
from .fourteen_score import same
from .snapshot import digest

EV = st.EV / "retry"
prior = st.prior
MODEL = st.MODEL
MODES = agent.MODES
FILES = (
    "aetheros/workbench/causal_actions.py",
    "aetheros/workbench/causal_retry.py",
    "aetheros/history/causal_retry_study.py",
    "aetheros/history/causal_retry_score.py",
    "scripts/aetheros_causal_retry.py",
    "docs/evidence/r5-03/retry/protocol.md",
)


def policy():
    inherited = st.policy()
    same(inherited, st.read(st.EV / "policy.json"))
    root = prior.base.eighteen.ROOT
    return dict(
        version=agent.VERSION,
        inherited=fingerprint(inherited),
        source={f: digest((root / f).read_bytes()) for f in FILES},
        scope=inherited["scope"],
        model=inherited["model"],
        options=inherited["options"],
        runtime=prior.VERSION,
        edits=agent.EDITS,
        probes_per_edit=1,
        routes=agent.REVISITS,
        catalog=causal_actions.LIMIT,
        checked=causal_actions.MAX_CHECKS,
        displayed=agent.OPTIONS,
        arms=list(MODES),
        share="same task, exact model payload and occurrence only",
        stop="first public pass, incomplete probe, edit cap or empty rule catalog",
        retries=0,
        primary_metric="hidden passes / all tickets",
    )


def register(base):
    return dict(
        scope=base["scope"],
        policy=fingerprint(policy()),
        inherited=fingerprint(base),
        tasks=base["tasks"],
        order={
            k: [MODES[0], *MODES[1:][:: (-1 if i % 2 else 1)]] for i, k in enumerate(base["tasks"])
        },
    )


def freeze():
    save_new(EV / "policy.json", policy())
    for scope in st.POPULATIONS:
        path = EV / scope
        path.mkdir(exist_ok=True)
        save_new(path / "plan.json", register(st.inputs(scope)[1]))


def inputs(scope, *, check_archive=True):
    data, base, hits = st.inputs(scope, check_archive=check_archive)
    same(policy(), st.read(EV / "policy.json"))
    plan = st.read(EV / scope / "plan.json")
    same(register(base), plan)
    return data, plan, hits


def turns(arm):
    for row in arm["attempts"]:
        if row["route"] is not None:
            yield row["route"]["turn"]
        if row["turn"] is not None:
            yield row["turn"]


def charge(mode, turn, reused):
    return dict(mode=mode, request=turn["request_sha256"], receipt=turn["sha256"], reused=reused)


async def compare(order, repo, ticket, hit, client, model, trace):
    """Keep responses paired without sharing evidence, execution or state across solvers."""
    cache, ledger = {}, []
    arms, programs, modules = {}, {}, {}
    for name in order:
        count = Counter()

        async def ask(prompt):
            require(name != "rules", "unexpected rule inference")
            key = fingerprint(client.payload(prompt, MODEL.arm))
            count[key] += 1
            slot = key, count[key]
            reused = slot in cache
            if not reused:
                answer, error, turn = await model(prompt)
                require(
                    turn["request_sha256"] == key and turn["version"] == prior.VERSION,
                    "model drift",
                )
                cache[slot] = turn
            else:
                turn = cache[slot]
                answer, error = client.verify(prompt, turn, MODEL.arm)
            ledger.append(charge(name, turn, reused))
            return answer, error, turn

        attempts, proposal = [], None
        if hit:
            item = grounded_revision.ground(ticket, hit)
            attempts, proposal = await agent.solve(repo, item, hit, ask, trace=trace, mode=name)
        record = dict(attempts=attempts, program=None, modules=None)
        if proposal:
            programs[name] = execution_context.bundle(repo, hit, proposal["code"])
            modules[name] = proposal["modules"]
            record.update(
                program=digest(programs[name].encode()),
                modules={p: digest(raw) for p, raw in modules[name].items()},
            )
        arms[name] = record
    return arms, ledger, programs, modules


async def generate(scope, roots, folder):
    data, plan, hits = inputs(scope, check_archive=False)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    client = prior.long_agent.transport(MODEL)
    client._mounts(MODEL.arm)
    records = {}
    for key, item in data["tickets"].items():
        saved = prior.resume(folder, key, fingerprint(plan))
        if saved is not None:
            records[key] = saved
            continue
        print(scope, key, "start", flush=True)
        repo, ticket = prior.base.protocol.inputs(roots, item)
        hit = hits[key]
        trace = prior.Witness(execution_context.spectrum)
        args = plan["order"][key], repo, ticket, hit, client
        session = None
        if hit:
            async with client.session(MODEL.arm) as (complete, session):
                require(session["version"] == prior.VERSION, "runtime drift")
                invoke = prior.autopilot.requester(client, MODEL.arm, complete)

                async def model(prompt):
                    answer, error, turn = await invoke(prompt)
                    print(
                        scope,
                        key,
                        prompt["stage"],
                        turn["usage"]["total_tokens"],
                        turn["elapsed_ms"],
                        flush=True,
                    )
                    return answer, error, turn

                arms, ledger, _, _ = await compare(*args, model, trace)
            require(session["removed"] and session["exited"], "unconfirmed session cleanup")
        else:
            arms, ledger, _, _ = await compare(*args, None, trace)
        row = dict(
            key=key,
            ticket=fingerprint(item),
            hit=fingerprint(hit),
            session=session,
            arms=arms,
            calls=trace.close(),
            ledger=ledger,
        )
        prior.finish(folder, key, row)
        records[key] = row
        print(scope, key, "sealed", flush=True)
    batch = dict(registration=fingerprint(plan), records=records, seal=fingerprint(records))
    prior.check_seal(plan, batch)
    prior.write(folder / "frozen.json", batch)
