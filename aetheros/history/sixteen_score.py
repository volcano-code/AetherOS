"""Verify every public decision and approval candidate before consulting hidden rows."""

from . import sixteen as trial
from .admission import require
from .admit_runner import fingerprint
from .fifteen_score import summarize, verify_read
from .fourteen_score import same
from .thirteen_oracle import observe


async def replay(repo, ticket, record, session, seen, execute):
    audit = record["audit"]
    client = trial.agent.models.transport(trial.MODEL)
    turns = iter(audit["arms"]["agent"]["turns"])
    proofs = iter(
        parts
        for arm in ("rules", "agent")
        for parts in audit["arms"][arm].get("proofs", {}).values()
    )
    stream = iter(record["stream"])

    async def ask(prompt):
        turn = next(turns)
        require(turn["version"] == session["version"], "model version changed")
        answer, error = client.verify(prompt, turn, trial.MODEL.arm)
        return answer, error, turn

    def trace(text, driver, rows):
        entry = next(stream)
        require(entry["request"] == fingerprint([text, driver, rows]), "execution changed")
        if execute:
            same(trial.linked.ctx.spectrum(text, driver, rows), entry["result"])
        return entry["result"]

    def encode(payload):
        data = audit["location"]["search"]["encoder"]
        if execute:
            fresh = trial.linked.call_search.bge._run(payload)
            for key in ("input_sha256", "cosines", "vectors_sha256", "calls", "version"):
                same(fresh[key], data[key])
        return data

    def read(cite, text):
        return verify_read(cite, text, next(proofs), seen)

    actual, changes = await trial.pair(repo, ticket, ask, read, trace, encode)
    require(all(list(i) == [] for i in (turns, proofs, stream)), "unused receipts")
    same(actual, audit)
    return changes


def grade(t, ctrl, audit, candidates, recorded=None):
    location = audit["location"]
    hit = location["probes"][location["choice"]] if location["choice"] is not None else None
    cite = hit["sites"]["A"] if hit else {}
    correct = bool(
        cite
        and cite["path"] == t["path"]
        and cite["revision"] == t["parent"]
        and cite["symbol"].split(".")[-1] == t["symbol"]
        and cite["start"] == t["lines"][0]
    )
    case = trial.CASES[t["id"]]
    rows = [case.rows[i] for i in ctrl["hidden"]]
    expected = [ctrl["after"][i] for i in ctrl["hidden"]]
    result = dict(located=correct, hidden=len(rows), arms={})
    for arm, program in candidates.items():
        a = audit["arms"][arm]
        source = None
        observations = []
        status = a["status"]
        if hit and not correct:
            status = "wrong_location"
        elif program is not None:
            require(correct and a["status"] == "public_pass", "bad candidate")
            source = a["attempts"][a["selected"]]["origin"]
            if recorded is None:
                observations = observe(program, case.driver.replace("ENTRY", t["symbol"]), rows)
            else:
                observations = recorded["arms"][arm]["observations"]
            require(len(observations) == len(rows), "missing held-out results")
            status = (
                "passed" if fingerprint(observations) == fingerprint(expected) else "hidden_failed"
            )
        result["arms"][arm] = dict(status=status, origin=source, observations=observations)
    return result


async def score(roots, plan, frozen, recorded=None, execute=False):
    trial.validate(plan)
    session = frozen["session"]
    require(
        session["removed"]
        and session["exited"]
        and session["arm"] == trial.MODEL.arm
        and frozen["plan"] == fingerprint(plan)
        and list(frozen["records"]) == list(trial.CASES),
        "broken seal",
    )
    if execute:
        same(trial.admit(roots), plan)
    seen = set()
    programs = {}
    for t in trial.tasks():
        k = t["id"]
        repo, ticket = trial.public(t, roots, plan)
        record = frozen["records"][k]
        changes = await replay(repo, ticket, record, session, seen, execute)
        location = record["audit"]["location"]
        programs[k] = {
            arm: None
            if edits is None
            else trial.linked.ctx.bundle(repo, location["probes"][location["choice"]], edits)
            for arm, edits in changes.items()
        }
    grades = {}
    for t in trial.tasks():
        k = t["id"]
        grades[k] = grade(
            t,
            plan["controls"][k],
            frozen["records"][k]["audit"],
            programs[k],
            None if execute or recorded is None else recorded["grades"][k],
        )
    result = dict(seal=fingerprint(frozen), grades=grades, summary=summarize(grades, frozen))
    if recorded is not None:
        same(recorded, result)
    return result
