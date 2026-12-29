"""One post-primary comparison of two request planners using the same R5-02 solver."""

from collections import Counter
import re

from aetheros.workbench import scoped_prompt
from . import reliable_study as study
from .admission import require
from .admit_runner import fingerprint
from .fourteen_score import same

EV = study.EV / "extension"
ARMS = ("reliable", "scoped")
read = study.read


def policy():
    initial = study.policy()
    same(initial, read(study.EV / "policy.json"))
    files = (
        "aetheros/workbench/scoped_prompt.py",
        "aetheros/workbench/expression_scope.py",
        "aetheros/history/reliable_confirmation.py",
        "aetheros/history/reliable_native.py",
        "scripts/aetheros_confirmation.py",
        "docs/evidence/r5-02/extension/protocol.md",
        "docs/evidence/r5-02/native-protocol.md",
    )
    root = study.base.eighteen.ROOT
    return dict(
        source={f: study.digest((root / f).read_bytes()) for f in files},
        inherited=fingerprint(initial),
        versions=dict(reliable=study.reliable_agent.VERSION, scoped=scoped_prompt.VERSION),
        target=initial["target"],
        primary=fingerprint(read(study.EV / "blind/public.json")),
    )


def register(data):
    primary = read(study.EV / "blind/public.json")
    tickets = list(data["tickets"].values())
    prior = list(primary["tickets"].values())
    parents = {t["parent"] for t in tickets}
    require(
        12 <= len(tickets) <= 16 and max(Counter(t["repo"] for t in tickets).values()) <= 6,
        "extension population",
    )
    require(
        len(parents) == len(tickets)
        and not parents.intersection(t["parent"] for t in prior)
        and not {t["issue"] for t in tickets}.intersection(t["issue"] for t in prior)
        and data["commitment"] != primary["commitment"],
        "primary overlap",
    )
    result = study.register(data, "blind")
    result.update(
        primary=fingerprint(primary),
        policy=fingerprint(policy()),
        order={k: list(ARMS)[:: -1 if i % 2 else 1] for i, k in enumerate(result["tasks"])},
    )
    return result


def disjoint(answer):
    """Only used after sealing, or privately by the curator. No new inputs go to the solver."""
    from .nineteen_pool import Exclusions

    old = read(study.EV / "blind/controls.json")
    same(fingerprint(old), read(study.EV / "blind/public.json")["commitment"])
    seen = Exclusions()
    commits = set()
    for cohort in (old, answer):
        for t in cohort["tasks"].values():
            pair = {t["parent"], t["fixed"]}
            require(not seen.overlaps(t) and not pair & commits, "task overlap")
            seen.remember(t)
            commits.update(pair)


def schedule(data, plan):
    same(register(data), plan)
    same(policy(), read(EV / "policy.json"))


def validate(data, plan, batch):
    from . import reliable_score as score

    schedule(data, plan)
    study.check_seal(plan, batch)
    sessions = set()
    for key, entry in batch["records"].items():
        ticket = data["tickets"][key]
        point = entry["location"]
        same(plan["order"][key], list(entry["arms"]))
        same(entry["ticket"], fingerprint(ticket))
        same(entry["encoder"]["profile"], fingerprint(study.vector_index.profile()))
        require(len(point["probes"]) <= study.autopilot.MAX_PROBES, "probe cap")
        session = entry["session"]
        if point["choice"] is None:
            require(session is None, "unexpected local model")
        else:
            require(
                point["probes"][point["choice"]].get("matched")
                and session["version"] == study.VERSION
                and session["arm"] == study.MODEL.arm
                and session["removed"] is True
                and session["exited"] is True
                and re.fullmatch("[0-9a-f]{64}", session["session_sha256"])
                and session["session_sha256"] not in sessions,
                "model session",
            )
            sessions.add(session["session_sha256"])
        for name, result in entry["arms"].items():
            score._attempts(result, point, ticket, "reliable")
            if name == "scoped":
                labels = result.get("scope_hints")
                require(
                    isinstance(labels, list)
                    and len(labels) == len(result["attempts"])
                    and all(type(x) is bool for x in labels),
                    "missing request planner decisions",
                )
            else:
                require("scope_hints" not in result, "mixed strategies")
        probes = sum(v.get("skip") in (None, "no_trace") for v in point["probes"])
        edits = [r for a in entry["arms"].values() for r in a["attempts"] if r.get("patch")]
        same(len(entry["calls"]), probes + len(edits))
        for row, call in zip(edits, entry["calls"][probes:], strict=True):
            if row["executed"]:
                same(row["observed"], call["observed"])


async def _pair(repo, ticket, entry, request, trace, order):
    point = entry["location"]
    programs = {}
    for name in order:
        ask = request(name)
        if name == "scoped" and point["choice"] is not None:
            sites = point["probes"][point["choice"]]["sites"]
            sources = study.atomic_edit.sources(repo, sites)
            ask = scoped_prompt.Client(ask, lambda: sources)
        result, program = await study.decide("reliable", repo, ticket, point, ask, trace)
        if name == "scoped":
            result["scope_hints"] = ask.applied if point["choice"] is not None else []
        if name in entry["arms"]:
            same(result, entry["arms"][name])
        else:
            entry["arms"][name] = result
        if program:
            programs[name] = program
    return programs


async def generate(data, plan, roots, folder):
    schedule(data, plan)
    require(not (EV / "controls.json").exists(), "held inputs already published")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    client = study.long_agent.transport(study.MODEL)
    client._mounts(study.MODEL.arm)
    vectors = study.vector_index.VectorIndex(path=folder / "vectors.sqlite")
    records = {}
    for key, item in data["tickets"].items():
        sealed = study.resume(folder, key, fingerprint(plan))
        if sealed is not None:
            records[key] = sealed
            continue
        print(key, "start", flush=True)
        repo, ticket = study.base.protocol.inputs(roots, item)
        trace = study.Witness(study.execution_context.spectrum)
        loc, enc = study.locate(repo, ticket, vectors, trace)
        entry = dict(
            key=key, ticket=fingerprint(item), location=loc, encoder=enc, arms={}, session=None
        )
        if loc["choice"] is None:
            entry["arms"] = {name: dict(attempts=[], program=None) for name in plan["order"][key]}
            entry["arms"]["scoped"]["scope_hints"] = []
        else:
            async with client.session(study.MODEL.arm) as (complete, session):
                require(session["version"] == study.VERSION, "model version")
                model = study.autopilot.requester(client, study.MODEL.arm, complete)

                def send(name):
                    async def ask(q):
                        ans, error, t = await model(q)
                        print(
                            key,
                            name,
                            q["stage"],
                            t["usage"]["total_tokens"],
                            t["elapsed_ms"],
                            flush=True,
                        )
                        return ans, error, t

                    return ask

                await _pair(repo, ticket, entry, send, trace, plan["order"][key])
            require(session["exited"] and session["removed"], "model cleanup")
            entry["session"] = session
        entry["calls"] = trace.close()
        study.finish(folder, key, entry)
        records[key] = entry
        print(key, "sealed", flush=True)
    batch = dict(registration=fingerprint(plan), records=records, seal=fingerprint(records))
    study.check_seal(plan, batch)
    study.write(folder / "frozen.json", batch)


async def replay(data, plan, batch, roots, *, execute=False, cache=None):
    validate(data, plan, batch)
    client = study.long_agent.transport(study.MODEL)
    vectors = study.vector_index.VectorIndex(path=cache) if cache else None
    programs = {}
    for key, entry in batch["records"].items():
        repo, ticket = study.base.protocol.inputs(roots, data["tickets"][key])
        trace = study.Witness(study.execution_context.spectrum if execute else None, entry["calls"])
        loc, _ = study.locate(repo, ticket, vectors, trace, entry["encoder"])
        same(loc, entry["location"])
        turns = {k: iter(r["turn"] for r in a["attempts"]) for k, a in entry["arms"].items()}

        def recall(name):
            async def ask(q):
                t = next(turns[name])
                return (*client.verify(q, t, study.MODEL.arm), t)

            return ask

        result = await _pair(repo, ticket, entry, recall, trace, plan["order"][key])
        require(all(next(v, None) is None for v in turns.values()), "unused reply")
        trace.close()
        programs.update({(key, k): v for k, v in result.items()})
        print(key, "replayed", flush=True)
    return programs


def grade_arm(group, located, control, observed):
    rows = group["attempts"]
    if not (group["program"] and located):
        require(observed is None, "unsubmitted result")
        if not rows:
            return "no_location"
        return rows[-1]["status"] if located else "wrong_location"
    expected = [control["after"][i] for i in control["hidden"]]
    require(isinstance(observed, list) and len(observed) == len(expected), "incomplete holdout")
    return "passed" if fingerprint(observed) == fingerprint(expected) else "hidden_failed"


def summarize(data, plan, batch, answer, observations):
    from . import reliable_score as score

    validate(data, plan, batch)
    score.controls(data, plan, answer)
    disjoint(answer)
    reports = {}
    seen = {}
    winners = {"both": [], "reliable": [], "scoped": [], "neither": []}
    for key, entry in batch["records"].items():
        task = answer["tasks"][key]
        loc = score.blind_score.located(task, entry["location"])
        report = {}
        for name, group in entry["arms"].items():
            obs = observations.get(key, {}).get(name)
            status = grade_arm(group, loc, answer["controls"][key], obs)
            if obs is not None:
                seen.setdefault(key, {})[name] = obs
            rows = group["attempts"]
            report[name] = dict(
                status=status,
                requests=len(rows),
                executions=sum(r["executed"] for r in rows),
                public=bool(group["program"]),
                errors=[r["error"] for r in rows],
            )
        succeeded = [n for n in ARMS if report[n]["status"] == "passed"]
        group_name = "both" if len(succeeded) == 2 else succeeded[0] if succeeded else "neither"
        winners[group_name].append(key)
        reports[key] = dict(repo=task["repo"], target=task["qualified"], located=loc, arms=report)
    same(observations, seen)
    totals = {}
    for name in ARMS:
        groups = {k: v["arms"][name]["attempts"] for k, v in batch["records"].items()}
        totals[name] = score.metrics(
            groups, {k: v["arms"][name]["status"] for k, v in reports.items()}
        )
        totals[name]["public_effects"] = score.effects(data, groups)
    return dict(
        scope="confirmation",
        adapted_requests=sum(
            sum(row["arms"]["scoped"]["scope_hints"]) for row in batch["records"].values()
        ),
        batch=fingerprint(batch),
        totals=totals,
        tasks=reports,
        paired=winners,
        correct_locations=sum(t["located"] for t in reports.values()),
        observations=observations,
    )


def collect():
    """Serve an independently checked summary without the fixtures or raw turns."""
    from . import reliable_native as native

    data, plan, batch, answer, report, upstream = (
        read(EV / (key + ".json"))
        for key in ("public", "plan", "frozen", "controls", "report", "native")
    )
    actual = summarize(data, plan, batch, answer, report["observations"])
    same(actual, report)
    checked = native.recount(batch, upstream["results"], arms=ARMS)
    same(checked, upstream)
    result = native.dashboard(actual, checked, arms=ARMS)
    result["adapted_requests"] = actual["adapted_requests"]
    return result
