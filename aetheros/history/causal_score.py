"""R5-03 post-seal verification and scoring. No model generation in this module."""

from collections import Counter
import re
from types import SimpleNamespace

from aetheros.workbench import execution_context, reliable_agent
from . import causal_study as study, reliable_score as prior, reliable_confirmation as confirmation
from .admission import require
from .admit_runner import fingerprint
from .fourteen_score import same

ARCHIVE = {
    "primary": (
        "70d270680ea1159cac0a5e571760a937362e71fe5985b6b26b9d3a95b5954eba",
        "deace5451364d5851c41ff399b586080266cc829dfa96755a2a20cbf1f40d89b",
    ),
    "extension": (
        "14348d6e9c333a39f91390eda9eb82aae1f897523dc6568d0f6f14ce34d68fca",
        "1d2a108054674ccc05ee1ad000f0d121d5aefb34c633d6db3b7b2076c5273918",
    ),
}
DIAGNOSTICS = study.agent.PLANNING
read = study.read


def _sha(v):
    return type(v) is str and bool(re.fullmatch(r"[0-9a-f]{64}", v))


def _receipt(t):
    u = t["usage"]
    require(
        t["sha256"] == fingerprint({k: v for k, v in t.items() if k != "sha256"})
        and _sha(t["request_sha256"])
        and t["version"] == study.prior.VERSION
        and t["model"] == study.MODEL.pin
        and t["finish"] in ("stop", "length")
        and type(t["response"]) is str
        and len(t["response"].encode()) <= 32768
        and all(
            type(v) is int and v > 0
            for v in (
                t["elapsed_ms"],
                t["elapsed_ns"],
                u["prompt_tokens"],
                u["completion_tokens"],
                u["total_tokens"],
            )
        )
        and u["completion_tokens"] <= study.prior.long_agent.LIMIT
        and u["total_tokens"] == u["prompt_tokens"] + u["completion_tokens"] <= 4096
        and t["elapsed_ns"] < (t["elapsed_ms"] + 1) * 1_000_000,
        "incomplete local response",
    )


def _arm(name, arm, hit, ticket, calls):
    rows = arm["attempts"]
    require(bool(rows) == bool(hit), "missing or extra turns")
    next_plan = "diagnose" if name == "causal" else None
    plans = edits = 0
    seen = set()
    for j, r in enumerate(rows):
        _receipt(r["turn"])
        if next_plan:
            require(
                r["stage"] == next_plan
                and not r["executed"]
                and not r["candidates"]
                and r["selected"] is None
                and r["status"] == ("fallback" if r["error"] else "diagnosed")
                and r["plan"]["at"] == r["evidence"]["at"]
                and len(rows) > j + 1,
                "missing or reordered diagnostic",
            )
            plans += 1
            next_plan = None
            continue
        require(
            r["stage"] == ("edit" if edits == 0 else "correct") and r["diagnostic"] == plans,
            "unexpected edit stage",
        )
        edits += 1
        candidates = r["candidates"]
        valid = [c for c in candidates if c["error"] is None]
        require(
            [c["role"] for c in candidates] in ([], ["fix", "other"])
            and (bool(candidates) or r["error"])
            and r["selected"] == (valid[0]["role"] if valid else None)
            and (r["turn"]["finish"] == "stop" or not candidates)
            and r["executed"] is (r["status"] in ("failed", "public_pass")),
            "invalid selection or execution",
        )
        if not valid:
            require(
                r["status"] == "rejected"
                and r["error"]
                and "syntax" not in r
                and "feedback" not in r,
                "unverified edit",
            )
            continue
        require(
            r["syntax"] == valid[0]["syntax"]
            and r["syntax"] not in seen
            and _sha(r["patch"])
            and r["at"] == valid[0]["at"]
            and r["hypothesis"] == valid[0]["hypothesis"],
            "duplicate or invented edit",
        )
        seen.add(r["syntax"])
        call = next(calls, None)
        require(call is not None and _sha(call["request"]), "missing execution receipt")
        obs = call["observed"]
        if not reliable_agent._confirmed(obs, len(ticket["inputs"])):
            require(
                r["status"] == "inconclusive"
                and j == len(rows) - 1
                and r["error"] == "incomplete_execution",
                "unconfirmed execution",
            )
            continue
        same(obs, r["observed"])
        error, facts = reliable_agent._diagnose(
            SimpleNamespace(**ticket), hit["observations"], obs, rows[:j]
        )
        same([error, facts], [r["error"], r["feedback"]])
        require(
            r["status"] == ("failed" if error else "public_pass") and (error or j == len(rows) - 1),
            "unconfirmed success or continued after acceptance",
        )
        if error and plans == 1:
            next_plan = "reconsider"
    passed = bool(rows and rows[-1]["status"] == "public_pass")
    require(
        edits <= study.agent.EDITS
        and plans <= (study.agent.DIAGNOSES if name == "causal" else 0)
        and (
            not rows or edits == study.agent.EDITS or passed or rows[-1]["status"] == "inconclusive"
        )
        and (
            (
                _sha(arm["program"])
                and arm["modules"]
                and all(_sha(h) for h in arm["modules"].values())
            )
            if passed
            else arm["program"] is None and arm["modules"] is None
        ),
        "submission drift or unexpected early stop",
    )


def verify(data, plan, hits, batch):
    study.prior.check_seal(plan, batch)
    sessions = set()
    for k, entry in batch["records"].items():
        hit = hits[k]
        item = data["tickets"][k]
        require(
            entry["ticket"] == fingerprint(item)
            and entry["hit"] == fingerprint(hit)
            and list(entry["arms"]) == plan["order"][k],
            "unpaired inputs",
        )
        session = entry["session"]
        if hit:
            require(
                session["version"] == study.prior.VERSION
                and session["arm"] == study.MODEL.arm
                and session["exited"] is True
                and session["removed"] is True
                and _sha(session["session_sha256"])
                and session["session_sha256"] not in sessions,
                "unconfirmed local session",
            )
            sessions.add(session["session_sha256"])
        else:
            require(session is None, "unexpected session")
        calls = iter(entry["calls"])
        for name, arm in entry["arms"].items():
            _arm(name, arm, hit, item, calls)
        require(next(calls, None) is None, "unexplained probe")


async def replay(data, plan, hits, batch, roots, *, execute=False):
    """Regenerate the exact requests, consume each receipt once, rebuild both patches."""
    verify(data, plan, hits, batch)
    client = study.prior.long_agent.transport(study.MODEL)
    programs, modules = {}, {}
    for key, entry in batch["records"].items():
        repo, ticket = study.prior.base.protocol.inputs(roots, data["tickets"][key])
        hit = hits[key]
        if execute and hit:
            parent = execution_context.bundle(repo, hit, {})
            same(
                execution_context.spectrum(parent, ticket.driver(hit["sites"]["A"]), ticket.inputs),
                hit["observations"],
            )
        trace = study.prior.Witness(execution_context.spectrum if execute else None, entry["calls"])
        for name, arm in entry["arms"].items():
            turns = iter(r["turn"] for r in arm["attempts"])

            async def ask(prompt):
                turn = next(turns, None)
                require(turn is not None, "missing local reply")
                return (*client.verify(prompt, turn, study.MODEL.arm), turn)

            result, program, files = await study.decide(name, repo, ticket, hit, ask, trace)
            require(next(turns, None) is None, "unused model reply")
            same(result, arm)
            if program:
                programs[key, name] = program
                modules[key, name] = files
        trace.close()
        print(plan["scope"], key, "replayed", flush=True)
    return programs, modules


def archive(scope):
    path = study.prior.EV / study.POPULATIONS[scope]
    batch, report = (read(path / (name + ".json")) for name in ("frozen", "report"))
    require(
        (fingerprint(batch), fingerprint(report)) == ARCHIVE[scope], "historical baseline drift"
    )
    return batch, report


def _usage(rows):
    turns = [r["turn"] for r in rows]
    return dict(
        requests=len(rows),
        tokens=sum(t["usage"]["total_tokens"] for t in turns),
        completion=sum(t["usage"]["completion_tokens"] for t in turns),
        model_ms=sum(t["elapsed_ms"] for t in turns),
    )


def breakdown(arm, status):
    rows = arm["attempts"]
    plans = [r for r in rows if r["stage"] in DIAGNOSTICS]
    edits = [r for r in rows if r["stage"] not in DIAGNOSTICS]
    errors = [r["error"] for r in edits if r["error"]]
    return dict(
        status=status,
        public=bool(arm["program"]),
        edits=len(edits),
        executions=sum(r["executed"] for r in edits),
        diagnostics=len(plans),
        faults=[r["plan"]["fault"] for r in plans],
        focus=[r["plan"]["at"] for r in plans],
        applied=[r["at"] for r in edits if r["executed"]],
        errors=errors,
        **_usage(rows),
    )


def metrics(data, arms, statuses):
    model = [r for arm in arms.values() for r in arm["attempts"]]
    plans = [r for r in model if r["stage"] in DIAGNOSTICS]
    by_key = {
        k: [r for r in arm["attempts"] if r["stage"] not in DIAGNOSTICS] for k, arm in arms.items()
    }
    edits = [r for rows in by_key.values() for r in rows]
    applied = sum(r["executed"] for r in edits)
    candidates = [c for r in edits for c in r["candidates"]]
    return dict(
        tasks=len(arms),
        contacted=sum(bool(rr) for rr in by_key.values()),
        edits=len(edits),
        executions=applied,
        execution_rate=prior._ratio(applied, len(edits)),
        coverage=sum(any(r["executed"] for r in rr) for rr in by_key.values()),
        attempts_without_result=sum(r["status"] == "inconclusive" for r in edits),
        diagnostics=_usage(plans),
        fallbacks=sum(r["status"] == "fallback" for r in plans),
        reconsidered=sum(r["stage"] == "reconsider" for r in plans),
        corrected_public=sum(
            bool(
                rows
                and rows[-1]["status"] == "public_pass"
                and any(r["status"] == "failed" for r in rows[:-1])
            )
            for rows in by_key.values()
        ),
        corrected_hidden=sum(
            statuses[k] == "passed" and any(r["status"] == "failed" for r in rr[:-1])
            for k, rr in by_key.items()
        ),
        public=sum(bool(arm["program"]) for arm in arms.values()),
        passed=sum(s == "passed" for s in statuses.values()),
        errors=dict(sorted(Counter(r["error"] for r in edits if r["error"]).items())),
        blocked=dict(sorted(Counter(c["error"] for c in candidates if c["error"]).items())),
        corrections=prior.effects(data, by_key),
        paid_calls=0,
        **_usage(model),
    )


def _paired(tasks, arm):
    groups = dict(both=[], causal_only=[], comparison_only=[], neither=[])
    for key, t in tasks.items():
        a, b = (t["arms"][x]["status"] == "passed" for x in ("causal", arm))
        group = "both" if a and b else "causal_only" if a else "comparison_only" if b else "neither"
        groups[group].append(key)
    return groups


def summarize(data, plan, hits, batch, answer, observations):
    verify(data, plan, hits, batch)
    prior.controls(data, dict(scope="blind"), answer)
    scope = plan["scope"]
    if scope == "extension":
        confirmation.disjoint(answer)
    legacy, report = archive(scope)
    tasks, consumed = {}, {}
    groups = {name: {} for name in (*study.ARMS, "reliable")}
    for k, row in batch["records"].items():
        task = answer["tasks"][k]
        loc = prior.blind_score.located(task, legacy["records"][k]["location"])
        cases = {}
        for name, arm in row["arms"].items():
            groups[name][k] = arm
            recorded = observations.get(k, {}).get(name)
            status = confirmation.grade_arm(arm, loc, answer["controls"][k], recorded)
            if recorded is not None:
                consumed.setdefault(k, {})[name] = recorded
            cases[name] = breakdown(arm, status)
        groups["reliable"][k] = legacy["records"][k]["arms"]["reliable"]
        old = report["tasks"][k]["arms"]["reliable"]
        cases["reliable"] = breakdown(groups["reliable"][k], old["status"])
        tasks[k] = dict(repo=task["repo"], target=task["qualified"], located=loc, arms=cases)
    same(consumed, observations)
    totals = {
        name: metrics(data, arms, {k: t["arms"][name]["status"] for k, t in tasks.items()})
        for name, arms in groups.items()
    }
    for k, field in [
        ("independent", "passed"),
        ("requests", "edits"),
        ("executions", "executions"),
        ("public", "public"),
    ]:
        same(totals["reliable"][field], report["totals"]["reliable"][k])
    return dict(
        scope=scope,
        batch=fingerprint(batch),
        tasks=tasks,
        totals=totals,
        paired={name: _paired(tasks, name) for name in ("reliable", "direct")},
        observations=observations,
    )
