"""Replay both public arms before revealing the held-out behavior."""

from . import fifteen as trial
from .admission import require
from .admit_runner import fingerprint
from .fourteen_score import match_replay, same
from .snapshot import digest
from .thirteen_oracle import observe


def verify_read(cite, text, proofs, seen):
    for i, proof in enumerate(proofs):
        part = text.encode()[:1024].decode("utf-8", errors="ignore")
        ref = dict(cite, part=i, function_digest=cite["sha256"], sha256=digest(part.encode()))
        trial.agent.engine.evidence_read.verify(ref, part, proof, seen)
        text = text[len(part) :]
    require(not text, "missing MCP evidence")
    return proofs


async def replay(repo, ticket, record, session, seen, execute):
    audit = record["audit"]
    client = trial.agent.models.transport(trial.MODEL)
    turns = iter(audit["arms"]["agent"]["turns"])
    proofs = iter(a["proofs"] for a in audit["arms"].values() if "proofs" in a)
    stream = iter(record["stream"])
    sources = {}

    async def ask(prompt):
        turn = next(turns)
        require(turn["version"] == session["version"], "model version changed")
        answer, error = client.verify(prompt, turn, trial.MODEL.arm)
        return answer, error, turn

    def trace(text, driver, rows):
        entry = next(stream)
        require(entry["request"] == fingerprint([text, driver, rows]), "execution changed")
        sources[digest(text.encode())] = text
        if execute:
            same(trial.agent.probe(text, driver, rows), entry["result"])
        return entry["result"]

    def read(cite, text):
        return verify_read(cite, text, next(proofs), seen)

    actual, code = await trial.pair(repo, ticket, ask, read, trace)
    require(all(list(i) == [] for i in (turns, proofs, stream)), "unused evidence")
    same(actual["location"], audit["location"])
    require(set(audit["arms"]) == {"rules", "agent"}, "unpaired")
    for name, arm in actual["arms"].items():
        match_replay(arm, audit["arms"][name], [sources[a["module"]] for a in arm["attempts"]])
    return code


def correct_location(t, audit):
    location = audit["location"]
    if location["choice"] is None:
        return False
    cite = location["probes"][location["choice"]]["cite"]
    return (
        cite["path"] == t["path"]
        and cite["symbol"].split(".")[-1] == t["symbol"]
        and cite["revision"] == t["parent"]
        and cite["start"] == t["lines"][0]
    )


def grade(t, ctrl, audit, codes, recorded=None):
    correct = correct_location(t, audit)
    case = trial.CASES[t["id"]]
    rows = [case.rows[i] for i in ctrl["hidden"]]
    expected = [ctrl["after"][i] for i in ctrl["hidden"]]
    result = dict(located=correct, hidden=len(rows), arms={})
    for arm, code in codes.items():
        a = audit["arms"][arm]
        source = None
        observations = []
        status = a["status"]
        if audit["location"]["choice"] is not None and not correct:
            status = "wrong_location"
        elif code is not None:
            require(correct and digest(code.encode()) == a["source"], "candidate mismatch")
            source = a["attempts"][a["selected"]]["origin"]
            if recorded is None:
                observations = observe(code, case.driver.replace("ENTRY", t["symbol"]), rows)
            else:
                observations = recorded["arms"][arm]["observations"]
            require(len(observations) == len(rows), "missing held-out results")
            status = (
                "passed" if fingerprint(observations) == fingerprint(expected) else "hidden_failed"
            )
        result["arms"][arm] = dict(status=status, origin=source, observations=observations)
    return result


def summarize(grades, frozen):
    wins, losses, both, neither = [], [], [], []
    direct = []
    totals = dict(calls=0, tokens=0, model_ms=0)
    for k, g in grades.items():
        a, b = g["arms"]["rules"], g["arms"]["agent"]
        passed = b["status"] == "passed"
        if passed and b["origin"] == "model":
            direct.append(k)
        if a["status"] == "passed":
            (both if passed else losses).append(k)
        else:
            (wins if passed else neither).append(k)
        for turn in frozen["records"][k]["audit"]["arms"]["agent"]["turns"]:
            totals["calls"] += 1
            totals["tokens"] += turn["usage"]["total_tokens"]
            totals["model_ms"] += turn["elapsed_ms"]
    return dict(
        tasks=len(grades),
        located=sum(v["located"] for v in grades.values()),
        rules=len(both + losses),
        agent=len(both + wins),
        direct=direct,
        agent_only=wins,
        rules_only=losses,
        both=both,
        neither=neither,
        delta_pp=round(100 * (len(wins) - len(losses)) / len(grades), 2),
        **totals,
    )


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
    codes = {}
    for t in trial.tasks():
        k = t["id"]
        codes[k] = await replay(
            *trial.public(t, roots, plan), frozen["records"][k], session, seen, execute
        )
    grades = {}
    for t in trial.tasks():
        k = t["id"]
        grades[k] = grade(
            t,
            plan["controls"][k],
            frozen["records"][k]["audit"],
            codes[k],
            None if execute or recorded is None else recorded["grades"][k],
        )
    result = dict(seal=fingerprint(frozen), grades=grades, summary=summarize(grades, frozen))
    if recorded is not None:
        same(recorded, result)
    return result
