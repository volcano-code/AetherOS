"""Companion ledger for the interrupted R5-02 development run only.

No slot can be substituted for the lost one. The complete-batch and blind
verifiers stay untouched. Generation never imports held-out controls here.
"""

from pathlib import Path
import re

from .admission import require
from .admit_runner import fingerprint
from .fourteen_score import same
from . import reliable_study as study

DEV = study.EV / "dev"
INCIDENT = "9c6e81e6e5d020d43edaa5086a2d349fee06ae912e5e4cdde3a2e834364d6f02"
read = study.read


def inputs():
    data = study.base.inputs()[0]
    plan = read(DEV / "plan.json")
    fixed = study.schedule(data, plan)
    loss = read(DEV / "incident.json")
    require(fingerprint(loss) == INCIDENT and plan["scope"] == "dev", "different interruption")
    same(loss["registration"], fingerprint(plan))
    same(plan["tasks"], [*loss["verified_prefix"], loss["interrupted"], *loss["remaining"]])
    return data, plan, fixed, loss


def _existing(folder, loss):
    key = loss["interrupted"]
    require(
        (folder / (key + ".started")).read_text() == loss["registration"]
        and not (folder / (key + ".json")).exists()
        and not (folder / (key + ".sealed")).exists(),
        "missing interruption or restarted slot",
    )
    records = {}
    for k, digest in loss["verified_prefix"].items():
        require((folder / (k + ".sealed")).is_file(), "missing prefix")
        records[k] = study.resume(folder, k, loss["registration"])
        same(fingerprint(records[k]), digest)
    return records


async def _remaining(key, ticket, location, roots, client):
    repo, public = study.base.protocol.inputs(roots, ticket)
    trace = study.Witness(study.execution_context.spectrum)
    session = None
    if location["choice"] is None:
        result, _ = await study.decide("reliable", repo, public, location, None, trace)
    else:
        async with client.session(study.MODEL.arm) as (complete, session):
            require(session["version"] == study.VERSION, "runtime drift")
            ask = study.autopilot.requester(client, study.MODEL.arm, complete)
            result, _ = await study.decide("reliable", repo, public, location, ask, trace)
        require(session["removed"] and session["exited"], "unconfirmed session")
    return dict(
        key=key,
        ticket=fingerprint(ticket),
        location=location,
        encoder=None,
        arms=dict(reliable=result),
        session=session,
        calls=trace.close(),
    )


async def complete_unstarted(folder, roots):
    """Resume only the never-started suffix of the original private folder."""
    data, _, fixed, loss = inputs()
    folder = Path(folder)
    records = _existing(folder, loss)
    client = study.long_agent.transport(study.MODEL)
    client._mounts(study.MODEL.arm)
    for key in loss["remaining"]:
        item = study.resume(folder, key, loss["registration"])
        if item is None:
            print(key, "start", flush=True)
            item = await _remaining(key, data["tickets"][key], fixed[key], roots, client)
            study.finish(folder, key, item)
        records[key] = item
        print(key, "sealed", flush=True)
    batch = dict(incident=INCIDENT, records=records, seal=fingerprint(records))
    validate(batch)
    study.write(folder / "partial.json", batch)


def validate(batch):
    from . import reliable_score as score

    data, _, fixed, loss = inputs()
    records = batch["records"]
    require(
        set(batch) == {"incident", "records", "seal"}
        and batch["incident"] == INCIDENT
        and batch["seal"] == fingerprint(records),
        "wrong partial seal",
    )
    same(list(records), [*loss["verified_prefix"], *loss["remaining"]])
    sessions = set()
    for key, entry in records.items():
        if key in loss["verified_prefix"]:
            same(fingerprint(entry), loss["verified_prefix"][key])
        ticket = data["tickets"][key]
        require(
            entry["key"] == key
            and entry["ticket"] == fingerprint(ticket)
            and entry["encoder"] is None
            and list(entry["arms"]) == ["reliable"],
            "changed slot",
        )
        same(entry["location"], fixed[key])
        arm = entry["arms"]["reliable"]
        score._attempts(arm, fixed[key], ticket, "reliable")
        same(len(entry["calls"]), sum(r["status"] != "rejected" for r in arm["attempts"]))
        session = entry["session"]
        if not arm["attempts"]:
            same(session, None)
            continue
        require(
            session["removed"] is True
            and session["exited"] is True
            and session["version"] == study.VERSION
            and session["arm"] == study.MODEL.arm
            and re.fullmatch("[0-9a-f]{64}", session["session_sha256"])
            and session["session_sha256"] not in sessions,
            "unverified local inference",
        )
        sessions.add(session["session_sha256"])
    return data


async def replay(batch, roots, execute=False):
    data = validate(batch)
    client = study.long_agent.transport(study.MODEL)
    programs = {}
    for key, entry in batch["records"].items():
        repo, ticket = study.base.protocol.inputs(roots, data["tickets"][key])
        trace = study.Witness(study.execution_context.spectrum if execute else None, entry["calls"])
        arm = entry["arms"]["reliable"]
        turns = iter(row["turn"] for row in arm["attempts"])

        async def replay_turn(prompt):
            turn = next(turns)
            answer, error = client.verify(prompt, turn, study.MODEL.arm)
            return answer, error, turn

        result, program = await study.decide(
            "reliable", repo, ticket, entry["location"], replay_turn, trace
        )
        same(arm, result)
        require(next(turns, None) is None, "unused turn")
        trace.close()
        if program:
            programs[key, "reliable"] = program
        print(key, "replayed", flush=True)
    return programs


def bounds(executions, requests, missing):
    require(0 <= executions <= requests and missing > 0, "invalid counts")
    return [round(n / (requests + missing), 6) for n in (executions, executions + missing)]


def summarize(batch, observations):
    """Matched 23-slot analysis. No placeholder turn, test result, or reconstructed receipt."""
    from . import atomic_score, reliable_score as score

    data = validate(batch)
    answer = read(study.base.BASE / "controls.json")
    score.controls(data, read(DEV / "plan.json"), answer)
    old = read(study.base.EV / "frozen.json")
    grades = read(study.base.EV / "report.json")
    same(fingerprint(old), atomic_score.BATCH)
    same(fingerprint(grades), atomic_score.REPORT)
    groups = {name: {} for name in study.ARMS}
    statuses = {name: {} for name in study.ARMS}
    seen = {}
    tasks = {}
    for key, entry in batch["records"].items():
        task = answer["tasks"][key]
        loc = score.blind_score.located(task, entry["location"])
        before = grades["tasks"][key]
        arm = entry["arms"]["reliable"]
        rows = arm["attempts"]
        if not rows:
            status = "no_location"
        elif not loc:
            status = "wrong_location"
        elif not arm["program"]:
            status = rows[-1]["status"]
        else:
            actual = observations[key]["reliable"]
            ctrl = answer["controls"][key]
            expected = [ctrl["after"][i] for i in ctrl["hidden"]]
            same(len(actual), len(expected))
            seen[key] = {"reliable": actual}
            status = "passed" if fingerprint(actual) == fingerprint(expected) else "hidden_failed"
        groups["baseline"][key] = old["records"][key]["attempts"]
        groups["reliable"][key] = rows
        statuses["baseline"][key] = before["status"]
        statuses["reliable"][key] = status
        tasks[key] = dict(located=loc, arms={k: dict(status=v[key]) for k, v in statuses.items()})
    same(seen, observations)
    totals = {}
    for name, all_rows in groups.items():
        totals[name] = score.metrics(all_rows, statuses[name])
        totals[name]["public_effects"] = score.effects(data, all_rows)
    current = totals["reliable"]
    return dict(
        scope="dev",
        complete=False,
        batch=fingerprint(batch),
        incident=INCIDENT,
        planned=len(data["tickets"]),
        unavailable=read(DEV / "incident.json")["interrupted"],
        full_rate_bounds=bounds(
            current["executions"], current["requests"], study.reliable_agent.ROUNDS
        ),
        totals=totals,
        tasks=tasks,
        observations=observations,
        correct_locations=sum(t["located"] for t in tasks.values()),
    )
