"""R5-03 independent evaluation of the frozen R5-03.2 solvers, with live localization."""

from collections import Counter

from aetheros.workbench import atomic_edit, execution_context
from aetheros.workbench.causal_evidence import Profile
from . import causal_retry_study as study, causal_retry_score as score
from .admission import require
from .admit_runner import fingerprint
from .fourteen_score import same
from .snapshot import digest

EV = study.st.EV / "holdout"
prior = study.prior
read = study.st.read
LIMIT = 10
CAP = 4
FILES = (
    "aetheros/history/causal_holdout.py",
    "scripts/aetheros_causal_holdout.py",
    "docs/evidence/r5-03/holdout/protocol.md",
)


def policy():
    previous = study.policy()
    same(previous, read(study.EV / "policy.json"))
    root = prior.base.eighteen.ROOT
    return dict(
        inherited=fingerprint(previous),
        strategy=previous["version"],
        source={p: digest((root / p).read_bytes()) for p in FILES},
        size=LIMIT,
        per_repo=CAP,
        probes=prior.autopilot.MAX_PROBES,
        encoder=fingerprint(prior.vector_index.profile()),
        earlier=prior.EXCLUSIONS,
        exclusions={
            s: fingerprint(read(prior.EV / s / "public.json"))
            for s in study.st.POPULATIONS.values()
        },
    )


def register(data):
    prior.base.protocol.check_tickets(data)
    tasks = list(data["tickets"].values())
    repos = Counter(t["repo"] for t in tasks)
    require(
        data["scope"] == "blind"
        and len(tasks) == LIMIT
        and len(repos) >= 3
        and max(repos.values()) <= CAP
        and all(len(t["inputs"]) == 4 for t in tasks),
        "unregistered population",
    )
    for name in study.st.POPULATIONS.values():
        old = read(prior.EV / name / "public.json")
        require(data["commitment"] != old["commitment"], "reused labels")
        for key in ("parent", "issue"):
            values = {t[key] for t in tasks}
            require(
                len(values) == len(tasks)
                and values.isdisjoint(t[key] for t in old["tickets"].values()),
                "task overlap",
            )
    order = study.register(dict(scope="blind", tasks=list(data["tickets"])))["order"]
    return dict(
        scope="blind",
        policy=fingerprint(policy()),
        public=fingerprint(data),
        tasks=list(data["tickets"]),
        order=order,
    )


def inputs():
    data = read(EV / "public.json")
    plan = read(EV / "plan.json")
    same(policy(), read(EV / "policy.json"))
    same(register(data), plan)
    return data, plan


def disjoint(answer):
    """Curator or post-seal audit only. R5-02 also checks changes through R4-25."""
    from .nineteen_pool import Exclusions

    seen = Exclusions()
    for scope in study.st.POPULATIONS.values():
        path = prior.EV / scope
        old = read(path / "controls.json")
        same(fingerprint(old), read(path / "public.json")["commitment"])
        for task in old["tasks"].values():
            seen.remember(task)
    for task in answer["tasks"].values():
        require(not seen.overlaps(task), "task overlap")
        seen.remember(task)


def chosen(location):
    probes = location["probes"]
    i = location["choice"]
    require(len(probes) <= prior.autopilot.MAX_PROBES, "too many public probes")
    if i is None:
        return None
    require(
        type(i) is int and 0 <= i < len(probes) and probes[i]["matched"] is True, "unmatched probe"
    )
    return probes[i]


def executable(repo, ticket, point):
    candidate = chosen(point)
    if candidate is None:
        return False
    sources = atomic_edit.sources(repo, candidate["sites"])
    profile = Profile(
        sources,
        candidate["observations"],
        ticket.expected,
        ticket.issue,
        aliases={"B": candidate.get("edge", {}).get("name")},
    )
    return bool(profile.ranked)


def hit(entry):
    candidate = chosen(entry["location"])
    require(
        type(entry["editable"]) is bool and (candidate is not None or not entry["editable"]),
        "invented location",
    )
    return candidate if entry["editable"] else None


def validate(data, plan, batch):
    prior.check_seal(plan, batch)
    hits = {}
    for key, entry in batch["records"].items():
        enc = entry["encoder"]
        ticket = data["tickets"][key]
        same(enc["profile"], fingerprint(prior.vector_index.profile()))
        same(enc["query"], digest(ticket["issue"].encode()))
        hits[key] = hit(entry)
        if hits[key]:
            same([o["value"] for o in hits[key]["observations"]], ticket["actual"])
        require(len(entry["search_calls"]) <= prior.autopilot.MAX_PROBES, "probe cap")
    score.verify(data, plan, hits, batch)
    return hits


async def generate(data, plan, roots, folder):
    require(not (EV / "controls.json").exists(), "answers already public")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    client = prior.long_agent.transport(study.MODEL)
    client._mounts(study.MODEL.arm)
    vectors = prior.vector_index.VectorIndex(path=folder / "vectors.sqlite")
    records = {}
    for key, item in data["tickets"].items():
        sealed = prior.resume(folder, key, fingerprint(plan))
        if sealed is not None:
            records[key] = sealed
            continue
        print(key, "start", flush=True)
        repo, ticket = prior.base.protocol.inputs(roots, item)
        search = prior.Witness(execution_context.spectrum)
        point, enc = prior.locate(repo, ticket, vectors, search)
        entry = dict(
            key=key,
            ticket=fingerprint(item),
            location=point,
            encoder=enc,
            search_calls=search.close(),
            editable=executable(repo, ticket, point),
            session=None,
        )
        target = hit(entry)
        trace = prior.Witness(execution_context.spectrum)
        args = plan["order"][key], repo, ticket, target, client
        if target:
            async with client.session(study.MODEL.arm) as (complete, session):
                require(session["version"] == prior.VERSION, "runtime drift")
                invoke = prior.autopilot.requester(client, study.MODEL.arm, complete)

                async def model(prompt):
                    result = await invoke(prompt)
                    print(
                        key,
                        prompt["stage"],
                        result[-1]["usage"]["total_tokens"],
                        result[-1]["elapsed_ms"],
                        flush=True,
                    )
                    return result

                arms, ledger, _, _ = await study.compare(*args, model, trace)
            require(session["exited"] and session["removed"], "unconfirmed cleanup")
            entry["session"] = session
        else:
            arms, ledger, _, _ = await study.compare(*args, None, trace)
        entry.update(arms=arms, ledger=ledger, calls=trace.close(), hit=fingerprint(target))
        prior.finish(folder, key, entry)
        records[key] = entry
        print(key, "sealed", flush=True)
    batch = dict(registration=fingerprint(plan), records=records, seal=fingerprint(records))
    validate(data, plan, batch)
    prior.write(folder / "frozen.json", batch)


async def replay(data, plan, batch, roots, *, execute=False, cache=None):
    hits = validate(data, plan, batch)
    vectors = prior.vector_index.VectorIndex(path=cache) if cache else None
    for k, entry in batch["records"].items():
        repo, ticket = prior.base.protocol.inputs(roots, data["tickets"][k])
        search = prior.Witness(
            execution_context.spectrum if execute else None, entry["search_calls"]
        )
        loc, _ = prior.locate(repo, ticket, vectors, search, entry["encoder"])
        search.close()
        same(loc, entry["location"])
        same(executable(repo, ticket, loc), entry["editable"])
    return await score.replay(data, plan, hits, batch, roots, execute=execute)


def controls(data, plan, answer):
    score.first.prior.controls(data, plan, answer)
    disjoint(answer)
    for k, t in data["tickets"].items():
        task = answer["tasks"][k]
        require(
            task["path"] not in t["issue"]
            and task["symbol"] not in t["issue"].split()
            and task["fixed"] not in str(t),
            "answer in issue",
        )


def summarize(data, plan, batch, answer, observed):
    validate(data, plan, batch)
    controls(data, plan, answer)
    tasks, consumed = {}, {}
    for k, row in batch["records"].items():
        task = answer["tasks"][k]
        loc = score.first.prior.blind_score.located(task, row["location"])
        arms = {}
        for name, arm in row["arms"].items():
            obs = observed.get(k, {}).get(name)
            verdict = score.first.confirmation.grade_arm(arm, loc, answer["controls"][k], obs)
            if not arm["attempts"] and chosen(row["location"]) is not None:
                verdict = (
                    "wrong_location" if not loc else "no_option" if row["editable"] else "no_anchor"
                )
            if obs is not None:
                consumed.setdefault(k, {})[name] = obs
            arms[name] = score.case(arm, verdict)
        tasks[k] = dict(
            repo=task["repo"],
            target=task["qualified"],
            located=loc,
            arms=arms,
            reproduced=chosen(row["location"]) is not None,
            editable=row["editable"],
            probes=len(row["location"]["probes"]),
        )
    same(consumed, observed)
    return dict(
        batch=fingerprint(batch),
        tasks=tasks,
        physical=score.costs(batch),
        totals={n: score.metrics([t["arms"][n] for t in tasks.values()]) for n in study.MODES},
        paired={n: score.paired(tasks, n) for n in ("ordered", "rules")},
        observations=observed,
    )
