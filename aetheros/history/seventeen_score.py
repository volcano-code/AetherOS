"""Verify every public decision and approval candidate before consulting hidden rows."""

from collections import Counter

from . import seventeen as trial, seventeen_extra as extra
from .admission import require
from .admit_runner import fingerprint
from .fifteen_score import summarize as paired, verify_read
from .fourteen_score import same
from .thirteen_oracle import observe


async def replay(repo, ticket, record, session, seen, execute):
    audit = record["audit"]
    client = trial.linked.transport(trial.MODEL)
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


def located(t, location):
    hit = location["probes"][location["choice"]] if location["choice"] is not None else None
    cite = hit["sites"]["A"] if hit else {}
    return bool(
        cite
        and cite["path"] == t["path"]
        and cite["revision"] == t["parent"]
        and cite["symbol"].split(".")[-1] == t["symbol"]
        and cite["start"] == t["lines"][0]
    )


def grade(t, ctrl, audit, candidates, recorded=None, cohort=trial):
    case = cohort.CASES[t["id"]]
    rows = [case.rows[i] for i in ctrl["hidden"]]
    expected = [ctrl["after"][i] for i in ctrl["hidden"]]
    result = dict(hidden=len(ctrl["hidden"]), arms={})
    for arm, program in candidates.items():
        location = audit["pure_location" if arm == "pure" else "location"]
        correct = located(t, location)
        result["pure_located" if arm == "pure" else "located"] = correct
        hit = location["choice"] is not None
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


def summarize(grades, frozen):
    result = paired(grades, frozen)
    result["pure_located"] = sum(g["pure_located"] for g in grades.values())
    result["coverage"] = {}
    agents = {k: r["audit"]["arms"]["agent"] for k, r in frozen["records"].items()}
    for name in ("pure", "rules", "agent"):
        records = {k: r["audit"]["arms"][name] for k, r in frozen["records"].items()}
        result["coverage"][name] = dict(
            executed=sum(bool(a.get("runs")) for a in records.values()),
            rule_pool_present=sum(bool(a.get("pool")) for a in records.values()),
            trials=sum(a.get("runs", 0) for a in records.values()),
            public=sum(a["status"] == "public_pass" for a in records.values()),
            passed=sum(g["arms"][name]["status"] == "passed" for g in grades.values()),
        )
    pure = {k for k, g in grades.items() if g["arms"]["pure"]["status"] == "passed"}
    agent = set(result["both"] + result["agent_only"])
    result.update(
        pure=len(pure),
        agent_over_pure=sorted(agent - pure),
        pure_over_agent=sorted(pure - agent),
        delta_from_pure_pp=round(100 * (len(agent) - len(pure)) / len(grades), 2),
        revised=[k for k in result["direct"] if len(agents[k]["turns"]) > 2],
        recovered_after_execution=[
            k for k in result["direct"] if any(a["failed"] for a in agents[k]["attempts"])
        ],
        fallback=sorted(agent - set(result["direct"])),
    )
    turns = [turn for a in agents.values() for turn in a["turns"]]
    result["generation"] = dict(
        input_tokens=sum(t["usage"]["prompt_tokens"] for t in turns),
        output_tokens=sum(t["usage"]["completion_tokens"] for t in turns),
        over_96=sum(t["usage"]["completion_tokens"] > 96 for t in turns),
        truncated=sum(t["finish"] == "length" for t in turns),
        errors=dict(Counter(x["error"] for a in agents.values() for x in a["rejected"])),
    )
    return result


async def score(roots, plan, frozen, recorded=None, execute=False, cohort=trial):
    cohort.validate(plan)
    session = frozen["session"]
    require(
        session["removed"]
        and session["exited"]
        and session["arm"] == trial.MODEL.arm
        and frozen["plan"] == fingerprint(plan)
        and list(frozen["records"]) == list(cohort.CASES),
        "broken seal",
    )
    if execute:
        same(cohort.admit(roots), plan)
    seen = set()
    programs = {}
    for t in cohort.tasks():
        k = t["id"]
        repo, ticket = cohort.public(t, roots, plan)
        record = frozen["records"][k]
        changes = await replay(repo, ticket, record, session, seen, execute)
        programs[k] = {
            arm: None
            if edits is None
            else trial.linked.ctx.bundle(repo, location["probes"][location["choice"]], edits)
            for arm, edits in changes.items()
            for location in [record["audit"]["pure_location" if arm == "pure" else "location"]]
        }
    grades = {}
    for t in cohort.tasks():
        k = t["id"]
        grades[k] = grade(
            t,
            plan["controls"][k],
            frozen["records"][k]["audit"],
            programs[k],
            None if execute or recorded is None else recorded["grades"][k],
            cohort,
        )
    result = dict(seal=fingerprint(frozen), grades=grades, summary=summarize(grades, frozen))
    if recorded is not None:
        same(recorded, result)
    return result


def unseen(initial, additional, frozen, extra_frozen):
    grades = {**initial["grades"], **additional["grades"]}
    records = {**frozen["records"], **extra_frozen["records"]}
    keys = [t["id"] for t in trial.tasks() + extra.tasks() if t["id"] not in extra.EXCLUDE]
    require(
        len(keys) == 10
        and initial["seal"] == fingerprint(frozen)
        and additional["seal"] == fingerprint(extra_frozen),
        "cohort seal",
    )
    summary = summarize({k: grades[k] for k in keys}, dict(records={k: records[k] for k in keys}))
    return dict(
        original=initial["seal"],
        supplemental=additional["seal"],
        included=keys,
        excluded=list(extra.EXCLUDE),
        summary=summary,
    )
