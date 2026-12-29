"""A second disjoint panel. See docs/evidence/r5-03/search/protocol.md.

Only the curator and the post-seal scorer can consume controls. Generation
and replay use the same public locator, providers, validators and stopping rule.
"""

from aetheros.workbench import causal_search, causal_retry, execution_context, grounded_revision
from . import causal_holdout as old, causal_retry_score as score
from .admission import require
from .admit_runner import fingerprint
from .fourteen_score import same
from .snapshot import digest

EV = old.EV.parent / "search"
prior = old.prior
MODEL = old.study.MODEL
read = old.read
MODES = ("rules", "guided", "adaptive")
FILES = (
    "aetheros/workbench/causal_context.py",
    "aetheros/workbench/causal_closure.py",
    "aetheros/workbench/causal_progress.py",
    "aetheros/workbench/causal_fragments.py",
    "aetheros/workbench/causal_boundaries.py",
    "aetheros/workbench/causal_search.py",
    "aetheros/history/causal_search_study.py",
    "scripts/aetheros_causal_search.py",
    "docs/evidence/r5-03/search/protocol.md",
)


def policy():
    inherited = old.policy()
    same(inherited, read(old.EV / "policy.json"))
    root = prior.base.eighteen.ROOT
    return dict(
        version=causal_search.VERSION,
        inherited=fingerprint(inherited),
        sources={p: digest((root / p).read_bytes()) for p in FILES},
        exclude=fingerprint(read(old.EV / "public.json")),
        size=old.LIMIT,
        per_repo=old.CAP,
        arms=list(MODES),
        edits=causal_search.EDITS,
        targets=causal_search.TARGETS,
        context=causal_search.BUDGET,
        rules=causal_search.fragments.LIMIT,
        model=MODEL.pin,
        retries=0,
        primary="independent passes / all registered tasks",
    )


def register(data):
    base = old.register(data)
    former = read(old.EV / "public.json")
    require(data["commitment"] != former["commitment"], "reused controls")
    for field in ("issue", "parent"):
        known = {t[field] for t in former["tickets"].values()}
        require(known.isdisjoint(t[field] for t in data["tickets"].values()), "task overlap")
    order = {k: list(MODES[i % 3 :] + MODES[: i % 3]) for i, k in enumerate(base["tasks"])}
    return dict(base, policy=fingerprint(policy()), order=order)


def inputs():
    data, plan = (read(EV / name) for name in ("public.json", "plan.json"))
    same(policy(), read(EV / "policy.json"))
    same(register(data), plan)
    return data, plan


def controls(data, plan, answer):
    from .nineteen_pool import Exclusions

    old.controls(data, plan, answer)
    previous = read(old.EV / "controls.json")
    same(fingerprint(previous), read(old.EV / "public.json")["commitment"])
    seen = Exclusions()
    for t in previous["tasks"].values():
        seen.remember(t)
    for t in answer["tasks"].values():
        require(not seen.overlaps(t), "overlap with previous independent set")
        seen.remember(t)


async def compare(order, repo, ticket, hit, client, model, trace):
    arms, programs, modules = {}, {}, {}
    charges = []
    for name in order:
        require(name in MODES and name not in arms, "unknown or repeated arm")

        async def ask(prompt):
            require(name != "rules", "rule model request")
            reply, error, turn = await model(prompt)
            key = fingerprint(client.payload(prompt, MODEL.arm))
            require(
                turn["version"] == prior.VERSION and turn["request_sha256"] == key, "model drift"
            )
            charges.append(old.study.charge(name, turn, False))
            return reply, error, turn

        rows, proposal = [], None
        if hit:
            policy = causal_retry if name == "guided" else causal_search
            rows, proposal = await policy.solve(
                repo, grounded_revision.ground(ticket, hit), hit, ask, trace=trace, mode=name
            )
        arm = dict(attempts=rows, program=None, modules=None)
        if proposal:
            text = execution_context.bundle(repo, hit, proposal["code"])
            programs[name], modules[name] = text, proposal["modules"]
            arm.update(
                program=digest(text.encode()),
                modules={p: digest(blob) for p, blob in modules[name].items()},
            )
        arms[name] = arm
    return arms, charges, programs, modules


def _audit(entry, ticket, order, sessions):
    target = old.hit(entry)
    encoder = entry["encoder"]
    same(entry["ticket"], fingerprint(ticket))
    same(encoder["profile"], fingerprint(prior.vector_index.profile()))
    same(encoder["query"], digest(ticket["issue"].encode()))
    same(entry["hit"], fingerprint(target))
    require(len(entry["search_calls"]) <= prior.autopilot.MAX_PROBES, "too many probes")
    require(list(entry["arms"]) == order and set(order) == set(MODES), "missing or reordered arm")
    session = entry["session"]
    if target:
        same([obs["value"] for obs in target["observations"]], ticket["actual"])
        require(
            session
            and session["version"] == prior.VERSION
            and session["arm"] == MODEL.arm
            and session["exited"] is True
            and session["removed"] is True
            and score.first._sha(session["session_sha256"])
            and session["session_sha256"] not in sessions,
            "bad inference session",
        )
        sessions.add(session["session_sha256"])
    else:
        require(session is None, "session without location")
    score._ledger(entry)
    require(all(r["reused"] is False for r in entry["ledger"]), "unregistered reuse")
    calls = iter(entry["calls"])
    for name, arm in entry["arms"].items():
        for i, row in enumerate(arm["attempts"]):
            if "movement" in row:
                move = row["movement"]
                require(
                    name != "guided"
                    and row["status"] == "failed"
                    and "continued" not in row
                    and move["source"] == row["at"] != move["to"]
                    and not row["feedback"]["regressed"]
                    and move["cases"] == row["feedback"]["failed"]
                    and move["cases"],
                    "unverified exception movement",
                )
                for idx in move["cases"]:
                    before = target["observations"][idx]["value"]
                    require(before[0] == "error", "unexpected prior value")
                    same(before, row["observed"][idx]["value"])
            if "continued" in row:
                prior_row = arm["attempts"][i - 1] if i else {}
                require(
                    prior_row.get("movement")
                    and prior_row["movement"]["to"] == row.get("at")
                    and row["origin"] == prior_row["origin"]
                    and row["continued"] == prior_row["patch"]
                    and row["continued"] != row.get("patch"),
                    "unbound continuation",
                )
        if name == "adaptive":
            # Same envelope as the earlier ordered arm, with one narrower rule slot.
            for i, row in enumerate(arm["attempts"]):
                require(
                    row["route"] is None and (row["origin"] == "written" or i == 1),
                    "invalid adaptive source",
                )
                if "syntax" in row:
                    same(row["evidence"]["at"], row["at"])
            score._arm("ordered", arm, target, ticket, calls)
        else:
            score._arm(name, arm, target, ticket, calls)
    require(next(calls, None) is None, "unconsumed public execution")


def validate(data, plan, batch):
    prior.check_seal(plan, batch)
    sessions = set()
    for k, entry in batch["records"].items():
        _audit(entry, data["tickets"][k], plan["order"][k], sessions)


async def _run(key, item, order, roots, client, vectors, *, recorded=None, execute=False):
    """Do not share candidate results across arms, even for identical candidate files."""
    repo, ticket = prior.base.protocol.inputs(roots, item)
    live = recorded is None
    probe = execution_context.spectrum if live or execute else None
    location = prior.Witness(probe, None if live else recorded["search_calls"])
    point, enc = prior.locate(
        repo, ticket, vectors, location, None if live else recorded["encoder"]
    )
    entry = dict(
        key=key,
        ticket=fingerprint(item),
        location=point,
        encoder=enc,
        search_calls=location.close(),
        editable=old.executable(repo, ticket, point),
        session=None if live else recorded["session"],
    )
    hit = old.hit(entry)
    trace = prior.Witness(probe, None if live else recorded["calls"])
    args = order, repo, ticket, hit, client
    if live and hit:
        async with client.session(MODEL.arm) as (complete, session):
            require(session["version"] == prior.VERSION, "unexpected runtime")
            request = prior.autopilot.requester(client, MODEL.arm, complete)

            async def ask(prompt):
                result = await request(prompt)
                turn = result[-1]
                print(
                    key,
                    prompt["stage"],
                    turn["usage"]["total_tokens"],
                    turn["elapsed_ms"],
                    flush=True,
                )
                return result

            result = await compare(*args, ask, trace)
        require(session["exited"] and session["removed"], "missing session cleanup")
        entry["session"] = session
    else:
        turns = iter([] if live else score._ledger(recorded))

        async def replay(prompt):
            turn = next(turns, None)
            require(turn is not None, "missing local receipt")
            return (*client.verify(prompt, turn, MODEL.arm), turn)

        result = await compare(*args, replay, trace)
        require(next(turns, None) is None, "unspent receipt")
    arms, ledger, programs, modules = result
    entry.update(arms=arms, ledger=ledger, calls=trace.close(), hit=fingerprint(hit))
    if not live:
        same(entry, recorded)
    return entry, programs, modules


async def generate(data, plan, roots, folder):
    require(not (EV / "controls.json").exists(), "answers already public")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    client = prior.long_agent.transport(MODEL)
    client._mounts(MODEL.arm)
    vectors = prior.vector_index.VectorIndex(path=folder / "vectors.sqlite")
    records = {}
    sessions = set()
    for k, item in data["tickets"].items():
        entry = prior.resume(folder, k, fingerprint(plan))
        if entry is None:
            print(k, "start", flush=True)
            entry, _, _ = await _run(k, item, plan["order"][k], roots, client, vectors)
            _audit(entry, item, plan["order"][k], sessions)
            prior.finish(folder, k, entry)
            print(k, "sealed", flush=True)
        else:
            _audit(entry, item, plan["order"][k], sessions)
        records[k] = entry
    batch = dict(registration=fingerprint(plan), records=records, seal=fingerprint(records))
    validate(data, plan, batch)
    prior.write(folder / "frozen.json", batch)


async def replay(data, plan, batch, roots, *, execute=False, cache=None):
    validate(data, plan, batch)
    client = prior.long_agent.transport(MODEL)
    vectors = prior.vector_index.VectorIndex(path=cache) if cache else None
    programs, modules = {}, {}
    for k, item in data["tickets"].items():
        _, text, files = await _run(
            k,
            item,
            plan["order"][k],
            roots,
            client,
            vectors,
            recorded=batch["records"][k],
            execute=execute,
        )
        for name in text:
            programs[k, name], modules[k, name] = text[name], files[name]
        print(k, "replayed", flush=True)
    return programs, modules


def paired(tasks, other):
    groups = dict(both=[], adaptive_only=[], other_only=[], neither=[])
    for k, t in tasks.items():
        a, b = (t["arms"][n]["passed"] for n in ("adaptive", other))
        label = "both" if a and b else "adaptive_only" if a else "other_only" if b else "neither"
        groups[label].append(k)
    return groups


def summarize(data, plan, batch, answer, observed):
    validate(data, plan, batch)
    controls(data, plan, answer)
    tasks, consumed = {}, {}
    for k, row in batch["records"].items():
        target = answer["tasks"][k]
        found = score.first.prior.blind_score.located(target, row["location"])
        arms = {}
        for name, arm in row["arms"].items():
            obs = observed.get(k, {}).get(name)
            require(
                (obs is not None) == bool(found and arm["program"]),
                "missing or extraneous held run",
            )
            verdict = score.first.confirmation.grade_arm(arm, found, answer["controls"][k], obs)
            if not arm["attempts"] and old.chosen(row["location"]) is not None:
                verdict = (
                    "wrong_location"
                    if not found
                    else "no_option"
                    if row["editable"]
                    else "no_anchor"
                )
            if obs is not None:
                consumed.setdefault(k, {})[name] = obs
            arms[name] = score.case(arm, verdict)
        tasks[k] = dict(
            repo=target["repo"],
            target=target["qualified"],
            located=found,
            arms=arms,
            reproduced=old.chosen(row["location"]) is not None,
            editable=row["editable"],
            probes=len(row["location"]["probes"]),
        )
    same(consumed, observed)
    return dict(
        batch=fingerprint(batch),
        tasks=tasks,
        physical=score.costs(batch),
        totals={n: score.metrics([t["arms"][n] for t in tasks.values()]) for n in MODES},
        paired={n: paired(tasks, n) for n in ("rules", "guided")},
        observations=observed,
    )
