"""Verify every public decision and approval candidate before consulting hidden rows."""

from dataclasses import asdict

from . import eighteen as trial
from .admission import require
from .admit_runner import fingerprint
from .fifteen_score import verify_read
from .fourteen_score import same
from .seventeen_score import grade, summarize as base_summary


async def replay(repo, ticket, record, session, seen, execute, profile):
    audit = record["audit"]
    client = trial.linked.transport(profile)
    turns = iter(audit["arms"]["agent"]["turns"])
    proofs = iter(
        parts
        for arm in ("pure", "rules", "agent")
        for parts in audit["arms"][arm].get("proofs", {}).values()
    )
    stream = iter(record["stream"])

    async def ask(prompt):
        turn = next(turns)
        require(turn["version"] == session["version"], "model version changed")
        answer, error = client.verify(prompt, turn, profile.arm)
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


async def score(roots, plan, frozen, recorded=None, execute=False, profile=trial.MODEL):
    trial.validate(plan)
    session = frozen["session"]
    require(
        frozen["profile"] == asdict(profile)
        and session["removed"]
        and session["exited"]
        and session["arm"] == profile.arm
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
        changes = await replay(repo, ticket, record, session, seen, execute, profile)
        programs[k] = {
            arm: None
            if edits is None
            else trial.linked.ctx.bundle(repo, location["probes"][location["choice"]], edits)
            for arm, edits in changes.items()
            for location in [record["audit"]["pure_location" if arm == "pure" else "location"]]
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
            trial,
        )
    result = dict(seal=fingerprint(frozen), grades=grades, summary=summarize(grades, frozen))
    if recorded is not None:
        same(recorded, result)
    return result


def summarize(grades, frozen):
    metrics = base_summary(grades, frozen)
    arms = [r["audit"]["arms"]["agent"] for r in frozen["records"].values()]
    failures = [f for a in arms for f in a["rejected"]]
    metrics["repeated"] = sum(bool(f.get("repeated")) for f in failures)

    # One strategy per decoded edit. A direct success is not in rejected.
    def alternatives(arm):
        decoded = sum(f.get("strategy") not in (None, "undecoded") for f in arm["rejected"])
        if arm["selected"] is not None and arm["attempts"][arm["selected"]]["origin"] == "model":
            decoded += 1
        return max(0, decoded - 1)

    metrics["alternatives"] = sum(map(alternatives, arms))
    return metrics


def conditions(record):
    """Compare every model-independent input. Encoder timings and proof nonces may differ."""
    audit = record["audit"]
    loc = audit["location"]
    search = loc["search"]
    encoder = search.get("encoder", {})
    identity = {
        k: encoder.get(k) for k in ("input_sha256", "cosines", "vectors_sha256", "calls", "version")
    }
    return dict(
        location=dict(loc, search=dict(search, encoder=identity)),
        rules={k: v for k, v in audit["arms"]["rules"].items() if k != "proofs"},
    )


def compare(left, right, q8, coder):
    require(
        left["profile"] == asdict(trial.MODEL)
        and right["profile"]["arm"] == "coder"
        and trial.agent.models.Profile(**right["profile"]).pin != trial.MODEL.pin
        and left["plan"] == right["plan"]
        and left["session"]["version"] == right["session"]["version"]
        and list(left["records"]) == list(right["records"]) == list(trial.CASES),
        "unpaired models",
    )
    passed = []
    for data, report in ((left, q8), (right, coder)):
        require(
            report["seal"] == fingerprint(data) and list(report["grades"]) == list(trial.CASES),
            "invalid report",
        )
        passed.append(
            {k for k, g in report["grades"].items() if g["arms"]["agent"]["status"] == "passed"}
        )
    for k in trial.CASES:
        same(conditions(left["records"][k]), conditions(right["records"][k]))
    a, b = passed
    return dict(
        tasks=len(trial.CASES),
        q8_only=sorted(a - b),
        coder_only=sorted(b - a),
        both=sorted(a & b),
        neither=sorted(set(trial.CASES) - a - b),
        coder_delta_pp=round(100 * (len(b) - len(a)) / len(trial.CASES), 2),
        q8=q8["summary"],
        coder=coder["summary"],
    )
