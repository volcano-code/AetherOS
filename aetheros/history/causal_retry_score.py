"""Post-seal verification for the R5-03.2 intervention comparison."""

from collections import Counter
from types import SimpleNamespace

from aetheros.workbench import execution_context, reliable_agent, reliable_edit
from aetheros.workbench.edit_policy import EditError
from . import causal_score as first, causal_retry_study as study
from .admission import require
from .admit_runner import fingerprint
from .fourteen_score import same

MODES = study.MODES
agent = study.agent
_sha = first._sha


def _choice(route, row):
    offered = route["offered"]
    require(
        0 < len(offered) <= agent.OPTIONS
        and len({o["syntax"] for o in offered}) == len(offered)
        and all(_sha(o["syntax"]) for o in offered),
        "invalid menu",
    )
    labels = [f"M{i + 1}" for i in range(len(offered))]
    try:
        reply, _ = reliable_edit.envelope(agent.schema(labels), route["turn"])
        error = None
    except EditError as exc:
        reply = dict(pick="write", prediction=None)
        error = exc.code
    same(
        [reply["pick"], reply["prediction"], error],
        [route["pick"], route["prediction"], route["error"]],
    )
    if reply["pick"] == "write":
        require(row["origin"] == "written", "unexpected fallback")
    else:
        choice = offered[labels.index(reply["pick"])]
        require(
            row["origin"] == "selected"
            and all(choice[k] == row.get(k) for k in ("syntax", "at", "kind")),
            "not the selected action",
        )


def _origin(mode, i, row):
    route = row["route"]
    origin = row["origin"]
    if route is not None:
        require(mode == "guided" and i > 0, "unregistered routing")
        _choice(route, row)
    if origin == "written":
        require(mode != "rules" and row["turn"] is not None, "missing authored turn")
        items = row["candidates"]
        valid = next((c for c in items if not c["error"]), None)
        require(
            [c["role"] for c in items] in ([], ["fix", "other"])
            and (items or row["error"])
            and (row["turn"]["finish"] == "stop" or not items)
            and row["selected"] == (valid["role"] if valid else None)
            and (not valid or all(valid[k] == row.get(k) for k in ("at", "syntax", "hypothesis"))),
            "invalid authored candidate",
        )
    else:
        allowed = (
            (mode == "rules" or (i > 0 and mode == "ordered"))
            if origin == "rule"
            else (origin == "selected" and route is not None)
        )
        require(
            allowed
            and row["selected"] == "option"
            and row["turn"] is None
            and not row["candidates"]
            and row["evidence"]["at"] == row["at"],
            "misattributed option",
        )


def _arm(name, arm, hit, ticket, calls):
    rows = arm["attempts"]
    require(
        len(rows) <= agent.EDITS
        and (hit or not rows)
        and (name == "rules" or bool(hit) == bool(rows)),
        "missing or extra attempts",
    )
    seen = set()
    for i, r in enumerate(rows):
        _origin(name, i, r)
        route = r["route"]
        require(
            r["stage"] == ("edit" if not i else "correct")
            and r["executed"] is (r["status"] in ("failed", "public_pass"))
            and (route is None or ("outcome" in route) == r["executed"]),
            "stage or execution drift",
        )
        if r["selected"] is None:
            require(
                r["status"] == "rejected"
                and r["error"]
                and not any(
                    k in r for k in ("syntax", "patch", "feedback", "observed", "hypothesis")
                ),
                "false rejection",
            )
            continue
        require(
            all(_sha(r[k]) for k in ("patch", "syntax", "hypothesis")) and r["syntax"] not in seen,
            "repeated or unbound patch",
        )
        seen.add(r["syntax"])
        call = next(calls, None)
        require(call is not None and _sha(call["request"]), "missing execution")
        obs = call["observed"]
        if not reliable_agent._confirmed(obs, len(ticket["inputs"])):
            require(
                r["error"] == "incomplete_execution"
                and i == len(rows) - 1
                and r["status"] == "inconclusive",
                "unconfirmed probe",
            )
            continue
        same(r["observed"], obs)
        error, facts = reliable_agent._diagnose(
            SimpleNamespace(**ticket), hit["observations"], obs, rows[:i]
        )
        same([error, facts], [r["error"], r["feedback"]])
        if route is not None:
            same(route["outcome"], agent._result(facts))
        require(
            r["status"] == ("failed" if error else "public_pass") and (error or i == len(rows) - 1),
            "false or ignored public success",
        )
    passed = bool(rows and rows[-1]["status"] == "public_pass")
    require(
        not rows
        or len(rows) == agent.EDITS
        or name == "rules"
        or passed
        or rows[-1]["status"] == "inconclusive",
        "premature stop",
    )
    if passed:
        require(
            _sha(arm["program"])
            and arm["modules"]
            and all(_sha(d) for d in arm["modules"].values()),
            "unbound submission",
        )
    else:
        require(arm["program"] is None and arm["modules"] is None, "unexpected submission")


def _ledger(entry):
    cache, ledger = {}, []
    physical = []
    for mode, arm in entry["arms"].items():
        count = Counter()
        for turn in study.turns(arm):
            first._receipt(turn)
            key = turn["request_sha256"]
            count[key] += 1
            slot = key, count[key]
            ledger.append(study.charge(mode, turn, slot in cache))
            if slot in cache:
                same(turn, cache[slot])
            else:
                cache[slot] = turn
                physical.append(turn)
    same(ledger, entry["ledger"])
    return physical


def verify(data, plan, hits, batch):
    study.prior.check_seal(plan, batch)
    sessions = set()
    for k, entry in batch["records"].items():
        hit = hits[k]
        item = data["tickets"][k]
        require(
            entry["ticket"] == fingerprint(item)
            and entry["hit"] == fingerprint(hit)
            and list(entry["arms"]) == plan["order"][k]
            and set(entry["arms"]) == set(MODES),
            "unpaired arms",
        )
        session = entry["session"]
        if hit:
            require(
                session
                and session["version"] == study.prior.VERSION
                and session["arm"] == study.MODEL.arm
                and session["exited"] is True
                and session["removed"] is True
                and _sha(session["session_sha256"])
                and session["session_sha256"] not in sessions,
                "unverified inference session",
            )
            sessions.add(session["session_sha256"])
        else:
            require(session is None, "unlocated session")
        _ledger(entry)
        calls = iter(entry["calls"])
        for name, arm in entry["arms"].items():
            _arm(name, arm, hit, item, calls)
        if hit:
            same(*[entry["arms"][m]["attempts"][0] for m in ("ordered", "guided")])
        require(next(calls, None) is None, "unexplained execution")


async def replay(data, plan, hits, batch, roots, *, execute=False):
    """Regenerate all requests and edits. Never start a model during verification."""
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
        turns = iter(_ledger(entry))

        async def ask(prompt):
            turn = next(turns, None)
            require(turn is not None, "missing response")
            return (*client.verify(prompt, turn, study.MODEL.arm), turn)

        arms, ledger, compiled, files = await study.compare(
            plan["order"][key], repo, ticket, hit, client, ask, trace
        )
        trace.close()
        require(next(turns, None) is None, "unused response")
        same([arms, ledger], [entry["arms"], entry["ledger"]])
        for name in compiled:
            programs[key, name] = compiled[name]
            modules[key, name] = files[name]
        print(plan["scope"], key, "replayed", flush=True)
    return programs, modules


def _usage(turns):
    return first._usage([dict(turn=t) for t in turns])


def costs(batch):
    entries = batch["records"].values()
    return dict(
        **_usage(t for row in entries for t in _ledger(row)),
        reused=sum(v["reused"] for row in entries for v in row["ledger"]),
    )


def case(arm, status):
    rows = arm["attempts"]
    submitted = bool(arm["program"])
    correction = any(r["status"] == "failed" for r in rows[:-1])
    routes = [r["route"] for r in rows if r["route"]]
    forecasts = [d for d in routes if d["prediction"] and "outcome" in d]
    written = [r for r in rows if r["origin"] == "written"]
    return dict(
        status=status,
        passed=status == "passed",
        public=submitted,
        origin=rows[-1]["origin"] if submitted else None,
        first=bool(submitted and len(rows) == 1),
        corrected_hidden=correction and status == "passed",
        corrected_public=correction and submitted,
        edits=len(rows),
        executions=sum(r["executed"] for r in rows),
        written=len(written),
        written_runs=sum(r["executed"] for r in written),
        selected=sum(r["origin"] == "selected" for r in rows),
        rule=sum(r["origin"] == "rule" for r in rows),
        routes=len(routes),
        invalid_routes=sum(bool(d["error"]) for d in routes),
        predictions=len(forecasts),
        matched=sum(d["prediction"] == d["outcome"] for d in forecasts),
        failures=[r["error"] for r in rows if r["error"]],
        **_usage(study.turns(arm)),
    )


def metrics(cases):
    counts = {
        k: sum(c[k] for c in cases)
        for k in (
            "passed",
            "public",
            "edits",
            "executions",
            "written",
            "written_runs",
            "selected",
            "rule",
            "corrected_hidden",
            "corrected_public",
            "routes",
            "invalid_routes",
            "predictions",
            "matched",
            "requests",
            "tokens",
            "completion",
            "model_ms",
        )
    }
    return dict(
        tasks=len(cases),
        **counts,
        execution_rate=first.prior._ratio(counts["executions"], counts["edits"]),
        written_rate=first.prior._ratio(counts["written_runs"], counts["written"]),
        coverage=sum(bool(c["executions"]) for c in cases),
        first_passes=sum(c["first"] and c["passed"] for c in cases),
        origins={
            name: sum(c["origin"] == name and c["passed"] for c in cases)
            for name in ("written", "selected", "rule")
        },
        paid_calls=0,
    )


def paired(tasks, other):
    groups = dict(both=[], guided_only=[], other_only=[], neither=[])
    for k, t in tasks.items():
        a, b = (t["arms"][n]["passed"] for n in ("guided", other))
        groups[
            "both" if a and b else "guided_only" if a else "other_only" if b else "neither"
        ].append(k)
    return groups


def summarize(data, plan, hits, batch, answer, observations):
    verify(data, plan, hits, batch)
    first.prior.controls(data, dict(scope="blind"), answer)
    scope = plan["scope"]
    if scope == "extension":
        first.confirmation.disjoint(answer)
    old, _ = first.archive(scope)
    tasks, consumed = {}, {}
    for k, row in batch["records"].items():
        t = answer["tasks"][k]
        located = first.prior.blind_score.located(t, old["records"][k]["location"])
        arms = {}
        for name, arm in row["arms"].items():
            obs = observations.get(k, {}).get(name)
            status = first.confirmation.grade_arm(arm, located, answer["controls"][k], obs)
            if name == "rules" and hits[k] and not arm["attempts"]:
                status = "no_option" if located else "wrong_location"
            if obs is not None:
                consumed.setdefault(k, {})[name] = obs
            arms[name] = case(arm, status)
        tasks[k] = dict(repo=t["repo"], target=t["qualified"], located=located, arms=arms)
    same(consumed, observations)
    return dict(
        scope=scope,
        batch=fingerprint(batch),
        tasks=tasks,
        physical=costs(batch),
        totals={n: metrics([t["arms"][n] for t in tasks.values()]) for n in MODES},
        paired={other: paired(tasks, other) for other in MODES if other != "guided"},
        observations=observations,
    )
