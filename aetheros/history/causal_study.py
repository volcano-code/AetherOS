"""R5-03 paired regression on disclosed R5-02 tasks. No hidden rows in generation."""

from dataclasses import asdict

from aetheros.workbench import causal_agent as agent, execution_context, grounded_revision
from . import reliable_study as prior
from .admission import require, save_new
from .admit_runner import fingerprint
from .fourteen_score import same
from .snapshot import digest

EV = prior.EV.parent / "r5-03"
BASE = "4d2cf5f6373693acb176f05711f71069d22dfc4d"
POPULATIONS = {"primary": "blind", "extension": "extension"}
ARMS = ("direct", "causal")
MODEL = prior.MODEL
read = prior.read
FILES = (
    "aetheros/workbench/causal_flow.py",
    "aetheros/workbench/causal_scope.py",
    "aetheros/workbench/causal_evidence.py",
    "aetheros/workbench/causal_edit.py",
    "aetheros/workbench/causal_prompt.py",
    "aetheros/workbench/causal_agent.py",
    "aetheros/history/causal_study.py",
    "aetheros/history/causal_score.py",
    "aetheros/history/causal_native.py",
    "scripts/aetheros_causal.py",
    "docs/evidence/r5-03/protocol.md",
)


def policy():
    # Verify original code without opening any historical candidate files.
    root = prior.base.eighteen.ROOT
    inherited = read(prior.EV / "extension/policy.json")
    main = read(prior.EV / "policy.json")
    same(fingerprint(inherited), "73b93c3a4a2cf5413c6d6db5446fe1c001621d840bc7b287120f26cee6f2e22f")
    same(fingerprint(main), inherited["inherited"])
    for path, sha in (main["source"] | inherited["source"]).items():
        require(digest((root / path).read_bytes()) == sha, "legacy source drift")
    client = prior.long_agent.transport(MODEL)
    return dict(
        version=agent.VERSION,
        base=BASE,
        inherited=fingerprint(inherited),
        source={f: digest((root / f).read_bytes()) for f in FILES},
        model=asdict(MODEL),
        runtime=prior.VERSION,
        options=client.OPTIONS,
        edits=agent.EDITS,
        diagnostic_calls=dict(direct=0, causal=agent.DIAGNOSES),
        rule_fallback=False,
        retries=0,
        stop="first public pass, incomplete run or edit cap",
        scope="previously disclosed regression",
        primary_metric="hidden passes / all tickets",
        archived="reliable",
    )


def public(scope):
    return read(prior.EV / POPULATIONS[scope] / "public.json")


def locations(scope):
    """During registration/replay only, extract contact points without any old model output."""
    records = read(prior.EV / POPULATIONS[scope] / "frozen.json")["records"]
    selected = {}
    for key, record in records.items():
        point = record["location"]
        selected[key] = None if point["choice"] is None else point["probes"][point["choice"]]
    return selected


def register(data, scope, hits):
    prior.base.protocol.check_tickets(data)
    keys = list(data["tickets"])
    require(
        scope in POPULATIONS
        and list(hits) == keys
        and len(keys) == (24 if scope == "primary" else 16),
        "different historical population",
    )
    for key, hit in hits.items():
        if hit:
            require(hit["matched"] is True, "untested location")
            same([r["value"] for r in hit["observations"]], data["tickets"][key]["actual"])
    return dict(
        scope=scope,
        policy=fingerprint(policy()),
        public=fingerprint(data),
        tasks=keys,
        hits=fingerprint(hits),
        order={k: list(ARMS)[:: (-1 if i % 2 else 1)] for i, k in enumerate(keys)},
    )


def freeze():
    EV.mkdir(exist_ok=True)
    save_new(EV / "policy.json", policy())
    for scope in POPULATIONS:
        data = public(scope)
        hits = locations(scope)
        path = EV / scope
        path.mkdir(exist_ok=True)
        prior.write(path / "locations.json", hits)
        save_new(path / "plan.json", register(data, scope, hits))


def inputs(scope, *, check_archive=True):
    path = EV / scope
    data = public(scope)
    hits = read(path / "locations.json")
    plan = read(path / "plan.json")
    same(policy(), read(EV / "policy.json"))
    if check_archive:
        same(locations(scope), hits)
    same(register(data, scope, hits), plan)
    return data, plan, hits


async def decide(name, repo, ticket, hit, ask, trace):
    require(name in ARMS, "unknown policy")
    if not hit:
        return dict(attempts=[], program=None, modules=None), None, None
    item = grounded_revision.ground(ticket, hit)
    attempts, proposal = await agent.solve(
        repo, item, hit, ask, trace=trace, diagnostic=name == "causal"
    )
    program = execution_context.bundle(repo, hit, proposal["code"]) if proposal else None
    files = proposal["modules"] if proposal else None
    result = dict(
        attempts=attempts,
        program=digest(program.encode()) if program else None,
        modules={p: digest(raw) for p, raw in files.items()} if files else None,
    )
    return result, program, files


async def generate(scope, roots, folder):
    data, plan, hits = inputs(scope, check_archive=False)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    client = prior.long_agent.transport(MODEL)
    client._mounts(MODEL.arm)
    records = {}
    for key, item in data["tickets"].items():
        earlier = prior.resume(folder, key, fingerprint(plan))
        if earlier is not None:
            records[key] = earlier
            continue
        print(scope, key, "start", flush=True)
        repo, ticket = prior.base.protocol.inputs(roots, item)
        hit = hits[key]
        trace = prior.Witness(execution_context.spectrum)
        row = dict(key=key, ticket=fingerprint(item), hit=fingerprint(hit), arms={}, session=None)
        if hit is None:
            for name in plan["order"][key]:
                row["arms"][name], _, _ = await decide(name, repo, ticket, hit, None, trace)
        else:
            # Same read-only weights, stateless prompts. No history from the other arm.
            async with client.session(MODEL.arm) as (complete, session):
                require(session["version"] == prior.VERSION, "runtime drift")
                model = prior.autopilot.requester(client, MODEL.arm, complete)

                async def ask(request):
                    answer, error, turn = await model(request)
                    require(turn["version"] == prior.VERSION, "runtime drift")
                    print(
                        scope,
                        key,
                        name,
                        request["stage"],
                        turn["usage"]["total_tokens"],
                        turn["elapsed_ms"],
                        flush=True,
                    )
                    return answer, error, turn

                for name in plan["order"][key]:
                    row["arms"][name], _, _ = await decide(name, repo, ticket, hit, ask, trace)
            require(session["removed"] and session["exited"], "unconfirmed session cleanup")
            row["session"] = session
        row["calls"] = trace.close()
        prior.finish(folder, key, row)
        records[key] = row
        print(scope, key, "sealed", flush=True)
    batch = dict(registration=fingerprint(plan), records=records, seal=fingerprint(records))
    prior.check_seal(plan, batch)
    prior.write(folder / "frozen.json", batch)
