"""Rebuild the decisions from receipts before grading non-public development examples."""

from collections import Counter
from . import twenty as trial, eighteen_score, nineteen_audit as prior
from .admission import require
from .admit_runner import fingerprint
from .fifteen_score import verify_read
from .fourteen_score import same
from .seventeen_score import grade, located
from .snapshot import digest
from aetheros.workbench import decision_events, long_agent


async def replay(t, scope, repo, ticket, record, version, seen, execute):
    audit = record["audit"]
    profile = trial.base.MODEL
    client = long_agent.transport(profile)
    turns = iter(audit["arms"]["agent"]["turns"])
    proofs = iter(
        parts for arm in prior.ARMS for parts in audit["arms"][arm].get("proofs", {}).values()
    )
    stream = iter(record["stream"])

    async def ask(prompt):
        turn = next(turns, None)
        require(turn and turn["version"] == version, "missing turn")
        answer, error = client.verify(prompt, turn, profile.arm)
        return answer, error, turn

    def read(cite, text):
        evidence = next(proofs, None)
        require(evidence is not None, "missing tool evidence")
        return verify_read(cite, text, evidence, seen)

    def trace(text, driver, rows):
        entry = next(stream, None)
        require(
            entry and entry["request"] == fingerprint([text, driver, rows]),
            "unpaired sandbox invocation",
        )
        if execute:
            same(long_agent.ctx.spectrum(text, driver, rows), entry["result"])
        return entry["result"]

    def encode(payload):
        require(scope == "primary", "diagnostic must not query retrieval")
        data = audit["location"]["search"]["encoder"]
        require(digest(payload) == data["input_sha256"], "encoder input drift")
        if execute:
            fresh = long_agent.call_search.bge._run(payload)
            for key in ("input_sha256", "cosines", "vectors_sha256", "calls", "version"):
                same(fresh[key], data[key])
        return data

    actual, changes = await trial.pair(t, scope, repo, ticket, ask, read, trace, encode)
    require(not list(turns) and not list(proofs) and not list(stream), "unconsumed receipts")
    same(actual, audit)
    programs = {}
    for arm, edits in changes.items():
        loc = actual["pure_location" if arm == "pure" else "location"]
        programs[arm] = (
            None
            if edits is None
            else long_agent.ctx.bundle(repo, loc["probes"][loc["choice"]], edits)
        )
    return programs


def summarize(old, plan, batch, grades, scope):
    """Count every edit including truncations. Never infer an execution from a public pass."""
    trial.seal(plan, batch, scope)
    require(list(grades) == plan[scope], "incomplete grades")
    rows = []
    for t in trial.targets(scope, plan):
        k = t["id"]
        rec = batch["records"][k]
        if scope == "primary":
            same(trial.conditions(rec), trial.conditions(old.frozen["records"][k]))
        audit = rec["audit"]
        control = old.plan["controls"][k]
        expected = [control["after"][i] for i in control["hidden"]]
        require(grades[k]["hidden"] == len(expected), "holdout count")
        for arm in prior.ARMS:
            location = audit["pure_location" if arm == "pure" else "location"]
            verified = located(t, location)
            result = grades[k]["arms"][arm]
            a = audit["arms"][arm]
            public = a["status"] == "public_pass"
            origin = a["attempts"][a["selected"]]["origin"] if public and verified else None
            require((a["selected"] is not None) == public, "invalid selection")
            observations = result["observations"]
            require(len(observations) == (len(expected) if origin else 0), "grade coverage")
            passed = bool(origin) and fingerprint(observations) == fingerprint(expected)
            outcome = a["status"]
            if not verified and location["choice"] is not None:
                outcome = "wrong_location"
            elif origin:
                outcome = "passed" if passed else "hidden_failed"
            require(outcome == result["status"] and result["origin"] == origin, "incorrect grade")
            if scope == "primary" and arm != "agent":
                same(result, old.report["grades"][k]["arms"][arm])
            if scope == "diagnostic":
                require(verified and location["search"]["given"], "incorrect supplied location")
            require(len(location["probes"]) <= plan["limits"]["probes"], "probe limit")
            events = a["events"]
            incomplete = {
                i
                for i, e in enumerate(e for e in events if e["executed"])
                if e["error"] == "incomplete_execution"
            }
            same(decision_events.events(a, incomplete), events)
            same(decision_events.counts(events), a["decision"]["counts"])
            rows.append(
                dict(
                    task=k,
                    arm=arm,
                    located=verified,
                    public=public,
                    outcome=outcome,
                    passed=passed,
                    origin=origin,
                    executions=a.get("runs", 0),
                    events=events,
                )
            )
    metrics = prior.summarize(rows)
    metrics["execution_pct"] = (
        round(100 * metrics["model_executions"] / metrics["edits"], 2) if metrics["edits"] else None
    )
    metrics["pass_pct"] = round(100 * metrics["independent"]["agent"] / metrics["tasks"], 2)
    metrics["not_executed"] = dict(
        Counter(
            e["error"]
            for r in rows
            if r["arm"] == "agent"
            for e in r["events"]
            if e["origin"] == "model" and e["round"] and not e["executed"]
        )
    )
    reference = eighteen_score.summarize(grades, batch)
    for key in ("tasks", "calls", "tokens", "model_ms", "direct", "fallback", "delta_pp"):
        same(metrics[key], reference[key])
    return dict(
        scope=scope,
        seal=fingerprint(batch),
        grades=grades,
        metrics=metrics,
        rows=rows,
        paired={k: reference[k] for k in ("agent_only", "rules_only", "both", "neither")},
    )


async def score(roots, old, plan, batch, scope, recorded=None, execute=False):
    trial.validate(plan, old)
    trial.seal(plan, batch, scope)
    if recorded is not None:
        require(recorded["seal"] == fingerprint(batch), "grade seal mismatch")
    seen = set()
    programs = {}
    tasks = trial.targets(scope, plan)
    for t in tasks:
        k = t["id"]
        repo, ticket = trial.base.public(t, roots, old.plan)
        programs[k] = await replay(
            t, scope, repo, ticket, batch["records"][k], batch["session"]["version"], seen, execute
        )
    # Do not run any held-out row until all public programs have been reconstructed.
    grades = {}
    for t in tasks:
        k = t["id"]
        existing = None if recorded is None or execute else recorded["grades"][k]
        grades[k] = grade(
            t,
            old.plan["controls"][k],
            batch["records"][k]["audit"],
            programs[k],
            existing,
            trial.base,
        )
    result = summarize(old, plan, batch, grades, scope)
    if recorded is not None:
        same(recorded, result)
    return result
