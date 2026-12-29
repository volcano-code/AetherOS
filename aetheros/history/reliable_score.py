"""Score only sealed model traces. Reconstruct public decisions before reading held-out rows."""

from collections import Counter
import re
from types import SimpleNamespace

from aetheros.workbench import execution_context, reliable_agent, vector_index
from . import atomic_score, blind_score, nineteen_pool as pool, reliable_study as study
from .admission import require
from .admit_runner import fingerprint
from .fourteen_score import same
from .fourteen_trace import failures

read = study.read


def _ratio(a, b):
    return round(a / b, 6) if b else None


def metrics(by_key, statuses):
    """Count physical turns, not just the parseable outputs or successful proposals."""
    same(sorted(by_key), sorted(statuses))
    groups = list(by_key.values())
    rows = [r for group in groups for r in group]
    candidates = [c for r in rows for c in r.get("candidates", [])]
    executed = sum(r["executed"] for r in rows)
    turns = [r["turn"] for r in rows]
    public = sum(r["status"] == "public_pass" for r in rows)
    eligible = sum(c["error"] is None for c in candidates)
    filtered = [c for c in candidates if c["error"]]
    return dict(
        tasks=len(groups),
        requests=len(rows),
        executions=executed,
        execution_rate=_ratio(executed, len(rows)),
        contacted=sum(bool(g) for g in groups),
        first_executions=sum(1 for g in groups if g and g[0]["executed"]),
        coverage=sum(any(r["executed"] for r in group) for group in groups),
        complete_rejections=sum(r["status"] == "rejected" for r in rows),
        unconfirmed=sum(r["status"] == "inconclusive" for r in rows),
        public=public,
        independent=sum(v == "passed" for v in statuses.values()),
        first_pass=sum(1 for g in groups if g and g[0]["status"] == "public_pass"),
        executed_after_rejection=sum(
            1 for g in groups if g and not g[0]["executed"] and any(r["executed"] for r in g[1:])
        ),
        corrected_after_execution=sum(
            1
            for g in groups
            if g
            and g[-1]["status"] == "public_pass"
            and any(r["status"] == "failed" for r in g[:-1])
        ),
        proposals=len(candidates),
        eligible=eligible,
        eligible_rate=_ratio(eligible, len(candidates)),
        per_role={
            role: dict(
                returned=sum(c["role"] == role for c in candidates),
                eligible=sum(c["role"] == role and not c["error"] for c in candidates),
                executed=sum(r["executed"] and r.get("selected") == role for r in rows),
                passed=sum(
                    r["status"] == "public_pass" and r.get("selected") == role for r in rows
                ),
            )
            for role in reliable_agent.ROLES
            if candidates
        },
        rejected_candidates=dict(sorted(Counter(c["error"] for c in filtered).items())),
        errors=dict(sorted(Counter(r["error"] for r in rows if r["error"]).items())),
        normalization=dict(
            sorted(
                Counter(
                    kind for item in [*rows, *candidates] for kind in item.get("repairs", [])
                ).items()
            )
        ),
        prompt_tokens=sum(t["usage"]["prompt_tokens"] for t in turns),
        completion_tokens=sum(t["usage"]["completion_tokens"] for t in turns),
        tokens=sum(t["usage"]["total_tokens"] for t in turns),
        model_ms=sum(t["elapsed_ms"] for t in turns),
        paid_calls=0,
    )


def _attempts(result, point, ticket, name):
    rows = result["attempts"]
    require(
        len(rows) <= reliable_agent.ROUNDS and bool(rows) == (point["choice"] is not None),
        "missing or extra model turns",
    )
    seen = set()
    for j, r in enumerate(rows):
        turn = r["turn"]
        use = turn["usage"]
        require(
            turn["sha256"] == fingerprint({k: v for k, v in turn.items() if k != "sha256"})
            and turn["version"] == study.VERSION
            and turn["model"] == study.MODEL.pin
            and turn["finish"] in ("stop", "length")
            and turn["usage"]["total_tokens"] == use["prompt_tokens"] + use["completion_tokens"]
            and 0 < use["completion_tokens"] <= study.long_agent.LIMIT
            and use["prompt_tokens"] > 0
            and use["total_tokens"] <= 4096
            and 0 < turn["elapsed_ns"] < (turn["elapsed_ms"] + 1) * 1_000_000,
            "bad inference receipt",
        )
        require(
            r["stage"] == ("correct" if j else "edit")
            and r["status"] in ("rejected", "inconclusive", "public_pass", "failed")
            and r["executed"] is (r.get("observed") is not None)
            and r["executed"] is (r["status"] in ("public_pass", "failed"))
            and (r["status"] not in ("public_pass", "inconclusive") or j == len(rows) - 1),
            "inconsistent public decision",
        )
        if name == "reliable":
            valid = [c for c in r["candidates"] if c["error"] is None]
            roles = [c["role"] for c in r["candidates"]]
            require(
                len(set(roles)) == len(roles)
                and set(roles) <= set(reliable_agent.ROLES)
                and (r["selected"] is not None) == bool(valid) == (r["status"] != "rejected")
                and (turn["finish"] == "stop" or not r["candidates"]),
                "invalid selection",
            )
            if valid:
                selected = [c for c in valid if c["role"] == r["selected"]]
                require(
                    len(selected) == 1
                    and selected[0]["syntax"] == r["syntax"]
                    and r["syntax"] not in seen,
                    "repeated or invented selection",
                )
                seen.add(r["syntax"])
        if r["executed"]:
            obs = r["observed"]
            require(
                reliable_agent._confirmed(obs, len(ticket["inputs"])), "unconfirmed observations"
            )
            bad = failures(obs, ticket["expected"])
            require((r["status"] == "failed") == bool(bad), "public score drift")
            if name == "reliable":
                parent = point["probes"][point["choice"]]["observations"]
                reason, details = reliable_agent._diagnose(
                    SimpleNamespace(**ticket), parent, obs, rows[:j]
                )
                same([reason, details], [r["error"], r["feedback"]])
            else:
                same(bad, r.get("failed", []))
    require(
        (
            not rows
            or len(rows) == reliable_agent.ROUNDS
            or rows[-1]["status"] in ("public_pass", "inconclusive")
        )
        and (result["program"] is not None) == bool(rows and rows[-1]["status"] == "public_pass"),
        "unconfirmed submission or early stop",
    )


def verify_generation(data, plan, batch):
    fixed = study.schedule(data, plan)
    study.check_seal(plan, batch)
    sessions = set()
    for key, entry in batch["records"].items():
        ticket = data["tickets"][key]
        point = entry["location"]
        require(
            list(entry["arms"]) == plan["order"][key] and entry["ticket"] == fingerprint(ticket),
            "unpaired inputs",
        )
        if fixed:
            same(point, fixed[key])
            require(entry["encoder"] is None, "unexpected reranking")
        else:
            encoded = entry["encoder"]
            require(
                encoded["profile"] == fingerprint(vector_index.profile())
                and 0 <= len(point["probes"]) <= study.autopilot.MAX_PROBES
                and (point["choice"] is None or point["probes"][point["choice"]].get("matched")),
                "invalid search evidence",
            )
        sess = entry["session"]
        if point["choice"] is None:
            require(sess is None, "unexpected inference session")
        else:
            require(
                sess["version"] == study.VERSION
                and sess["arm"] == study.MODEL.arm
                and sess["removed"] is True
                and sess["exited"] is True
                and re.fullmatch(r"[0-9a-f]{64}", sess["session_sha256"])
                and sess["session_sha256"] not in sessions,
                "unconfirmed local session",
            )
            sessions.add(sess["session_sha256"])
        for name, result in entry["arms"].items():
            _attempts(result, point, ticket, name)
        n = sum(
            r["status"] != "rejected" for arm in entry["arms"].values() for r in arm["attempts"]
        )
        require(
            n <= len(entry["calls"]) <= n + (0 if fixed else study.autopilot.MAX_PROBES),
            "unexplained public execution",
        )


async def replay(data, plan, batch, roots, *, execute=False, cache=None):
    """Consume each actual receipt once. This path never starts a model."""
    verify_generation(data, plan, batch)
    client = study.long_agent.transport(study.MODEL)
    vectors = vector_index.VectorIndex(path=cache) if cache is not None else None
    programs = {}
    for key, entry in batch["records"].items():
        repo, ticket = study.base.protocol.inputs(roots, data["tickets"][key])
        trace = study.Witness(execution_context.spectrum if execute else None, entry["calls"])
        point = entry["location"]
        if plan["scope"] == "blind":
            reconstructed, _ = study.locate(repo, ticket, vectors, trace, entry["encoder"])
            same(reconstructed, point)
        for name, record in entry["arms"].items():
            turns = iter(r["turn"] for r in record["attempts"])

            async def ask(prompt):
                turn = next(turns)
                a, e = client.verify(prompt, turn, study.MODEL.arm)
                return a, e, turn

            result, program = await study.decide(name, repo, ticket, point, ask, trace)
            require(next(turns, None) is None, "unused reply")
            same(result, record)
            if program:
                programs[key, name] = program
        trace.close()
        print(key, "replayed", flush=True)
    return programs


def previous(roots, legacy):
    """Offline audit of the prior project tree and the already disclosed historical changes."""
    prior = read(study.base.BASE / "controls.json")
    locations = {slug: legacy[slug.split("/")[1]] for slug in pool.SOURCES}
    locations.update({slug: roots[slug.split("/")[1]] for slug in prior["sources"]})
    saved = pool.BASE
    try:
        pool.BASE = study.BASELINE
        seen = pool.prior_cases(locations)
    finally:
        pool.BASE = saved
    for task in (prior["tasks"] | prior["native"]).values():
        seen.remember(task)
    serial = {
        k: sorted([sorted(x) if isinstance(x, frozenset) else x for x in v], key=fingerprint)
        for k, v in vars(seen).items()
    }
    require(fingerprint(serial) == study.EXCLUSIONS, "different prior corpus")
    return seen


def history(answer, roots, legacy=None, execute=False):
    """Recheck the actual changed symbols, source ancestry and token deltas."""
    same(answer["sources"], read(study.base.BASE / "controls.json")["sources"])
    seen = previous(roots, legacy) if legacy else None
    blind_score.check_history(answer, roots, execute)
    for task in answer["tasks"].values():
        root = roots[task["repo"].split("/")[1]]
        pair = []
        for index, revision in enumerate((task["parent"], task["fixed"])):
            info = pool.functions_at(root, revision, task["path"])[task["qualified"]]
            require(info[0]["start"] == task["lines"][index], "shifted function")
            pair.append(info[1])
        require(pool.change_signature(*pair) == task["change_sha256"], "changed patch signature")
        subject = pool.git(root, "log", "-1", "--format=%s", task["fixed"]).decode().strip()
        require(
            subject == task["title"]
            and task["issues"] == sorted({int(n) for n in re.findall(r"#(\d{1,9})\b", subject)}),
            "different historical subject",
        )
        if seen:
            require(not seen.overlaps(task), "previously disclosed repair")
            seen.remember(task)


def controls(data, plan, answer):
    require(
        data["commitment"] == fingerprint(answer)
        and list(data["tickets"]) == list(answer["tasks"]) == list(answer["controls"]),
        "different hidden set",
    )
    if plan["scope"] == "blind":
        require(answer["base"] == study.BASELINE and not answer.get("native"), "different history")
    seen = pool.Exclusions()
    for key, t in answer["tasks"].items():
        require(t["id"] == key and not seen.overlaps(t), "overlapping repair")
        seen.remember(t)
        blind_score.check_partition(data["tickets"][key], t, answer["controls"][key])


def hidden(programs, answer, batch):
    observations = {}
    for (key, name), program in programs.items():
        task = answer["tasks"][key]
        if not blind_score.located(task, batch["records"][key]["location"]):
            continue
        ctrl = answer["controls"][key]
        rows = [ctrl["rows"][i] for i in ctrl["hidden"]]
        driver = ctrl["driver"].replace("ENTRY", task["symbol"])
        result = blind_score.oracle.observe(program, driver, rows)
        observations.setdefault(key, {})[name] = result
    return observations


def effects(data, by_key):
    counts = dict(same_output=0, improved=0, new_regression=0, net_improvement=0)
    for key, rows in by_key.items():
        ticket = data["tickets"][key]
        actual = ticket["actual"]
        original = set(failures([dict(value=v) for v in actual], ticket["expected"]))
        for row in rows:
            if row["executed"]:
                observed = row["observed"]
                bad = set(failures(observed, ticket["expected"]))
                counts["same_output"] += int(not failures(observed, actual))
                counts["improved"] += int(bool(original - bad))
                counts["new_regression"] += int(bool(bad - original))
                counts["net_improvement"] += int(len(bad) < len(original))
    return counts


def summarize(data, plan, batch, answer, observations):
    controls(data, plan, answer)
    verify_generation(data, plan, batch)
    reports = {}
    seen = {}
    table = {}
    for key, entry in batch["records"].items():
        task = answer["tasks"][key]
        loc = entry["location"]
        located = blind_score.located(task, loc)
        ctrl = answer["controls"][key]
        want = [ctrl["after"][i] for i in ctrl["hidden"]]
        out = dict(repo=task["repo"], target=task["qualified"], located=located, arms={})
        for name, result in entry["arms"].items():
            rows = result["attempts"]
            table.setdefault(name, {})[key] = rows
            if not rows:
                status = "no_location"
            elif not located:
                status = "wrong_location"
            elif not result["program"]:
                status = rows[-1]["status"]
            else:
                actual = observations[key][name]
                require(len(actual) == len(want), "missing independent result")
                seen.setdefault(key, {})[name] = actual
                status = "passed" if fingerprint(want) == fingerprint(actual) else "hidden_failed"
            out["arms"][name] = dict(
                status=status,
                requests=len(rows),
                executions=sum(r["executed"] for r in rows),
                public=bool(result["program"]),
                errors=[r["error"] for r in rows],
                selected=[r.get("selected") for r in rows],
            )
        reports[key] = out
    same(seen, observations)
    totals = {
        k: metrics(v, {i: s["arms"][k]["status"] for i, s in reports.items()})
        for k, v in table.items()
    }
    if plan["scope"] == "dev":
        legacy = read(study.base.EV / "frozen.json")
        old = read(study.base.EV / "report.json")
        require(
            fingerprint(legacy) == atomic_score.BATCH and fingerprint(old) == atomic_score.REPORT,
            "changed historical baseline",
        )
        table["baseline"] = {k: v["attempts"] for k, v in legacy["records"].items()}
        totals["baseline"] = metrics(
            table["baseline"],
            {k: v["status"] for k, v in old["tasks"].items()},
        )
    for name, items in table.items():
        totals[name]["public_effects"] = effects(data, items)
    paired = {}
    if plan["scope"] == "blind":
        for metric in ("executions", "public", "independent"):

            def success(task, arm):
                value = task["arms"][arm]
                return (
                    value["status"] == "passed" if metric == "independent" else bool(value[metric])
                )

            groups = {"both": [], "baseline_only": [], "reliable_only": [], "neither": []}
            for k, v in reports.items():
                a, b = (success(v, arm) for arm in study.ARMS)
                groups[
                    "both"
                    if a and b
                    else "baseline_only"
                    if a
                    else "reliable_only"
                    if b
                    else "neither"
                ].append(k)
            paired[metric] = groups
    return dict(
        scope=plan["scope"],
        batch=fingerprint(batch),
        totals=totals,
        correct_locations=sum(v["located"] for v in reports.values()),
        tasks=reports,
        paired=paired,
        observations=observations,
    )
