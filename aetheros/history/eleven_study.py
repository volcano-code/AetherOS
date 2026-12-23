"""Pre-register model identity as the only treatment. Both arms share the same parent traces."""
from collections import Counter
import re
from time import monotonic_ns

from . import eleven_agent as agent, eleven_claw, eleven_model, eleven_older, eleven_recent
from . import path_trace, path_study, study_v4 as s, ten_catalog as catalog, ten_study as base
from .admission import require
from .admit_runner import fingerprint
from .pilot_batch import save
from .snapshot import digest
from .ten_study import assess, final

KEYS = [f"V{i:02}" for i in range(1, 11)]
ARMS = tuple(eleven_model.PROFILES)
PUBLIC = catalog.ROOT/"docs/evidence/r4-11"
SOURCES = path_study.SOURCES + ["scripts/aetheros_eleven.py"] + [
    "aetheros/history/eleven_" + name + ".py" for name in
    ("agent", "claw", "older", "recent", "model", "worker", "patch", "study")]


def cohort():
    cases = (*eleven_recent.cohort(), *eleven_older.cohort(), *eleven_claw.cohort())
    require([c.key for c in cases] == KEYS, "wrong order")
    return cases


def validate_controls(results, seen):
    require(set(results) == set(KEYS), "incomplete admissions")
    catalog.controls(dict(zip(catalog.KEYS, (results[k] for k in KEYS), strict=True)), seen)


def policy():
    return dict(version="R4-11.1", schedule=KEYS, arms=ARMS, source_sha256=catalog.sources(SOURCES),
                model=eleven_model.profile(), image=s.PYTEST_IMAGE, backend=s.DockerTestBackend(s.PYTEST_IMAGE).digest,
                mcp=s.agent.evidence_read.locator.MCP_IMAGE,
                limits=dict(turns=2, reads=1, files=1, ranges=4, traces_per_pair=1, operator_probes=agent.LIMIT,
                            public_probes=agent.LIMIT+2, retry=0, tokens_per_call=eleven_model.LIMIT, paid_calls=0),
                design=dict(scope="five parent modules, trace from public single module fixture is a strong hint",
                            comparison="same parent, public trace, selected function, prompt, policies and budgets",
                            treatment="different model and tokenizer, no history, no thinking, CPU only",
                            flow="one initial edit, feedback repair if needed, then bounded AST candidates",
                            dispatch="independent slots, no retries; group in sessions to reuse weights only",
                            grade="seal both arms before grading; first public pass only; no private feedback",
                            target="four of ten per arm; separate model-only and rule-assisted counts",
                            success="regression and independent suites twice against identical tree",
                            timing="sum slot durations excluding shared trace, model startup, teardown and grading"))


def build(repo, results):
    validate_controls(results, set())
    cases = cohort()
    past = b"\n".join(p.read_bytes() for p in (catalog.ROOT/"docs/evidence").glob("r[34]-*/**/*.json")
                      if re.fullmatch("r[34]-0[1-9]|r[34]-10", p.relative_to(catalog.ROOT/"docs/evidence").parts[0])
                      and p.stat().st_size < 8_000_000)
    old = (*catalog.cohort(), *path_study.cohort())
    require(len({c.repository for c in cases}) == 2
            and len({r.commit for c in cases for r in (c.parent, c.fixed)}) == 20
            and len({(c.repository, c.path, c.symbol) for c in (*old, *cases)}) == 30
            and all(r.commit.encode() not in past for c in cases for r in (c.parent, c.fixed)),
            "require ten new independent defects")
    return dict(policy(), controls=results, tasks=[dict(c.spec(repo), symbol=c.symbol) for c in cases])


def approved(repo, pin):
    record = s.pair_protocol.load_checked(PUBLIC/"plan.json", pin)
    require(fingerprint(build(repo, record["controls"])) == fingerprint(record), "policy drift")
    return record


def traces(repo, pin, folder):
    plan = approved(repo, pin)
    folder.mkdir(mode=0o700)
    records = {}
    for case in cohort():
        task = case.inputs(repo)
        parent = plan["controls"][case.key]["public"]["parent"]
        trace = path_trace.capture(case, task, parent)
        path_trace.inspect_trace(task, parent, trace, set())
        records[case.key] = trace
    save(folder/"traces.json", dict(plan_sha256=pin, records=records))
    return digest((folder/"traces.json").read_bytes())


def load_traces(folder, pin, sha):
    doc = s.pair_protocol.load_checked(folder/"traces.json", sha)
    require(doc["plan_sha256"] == pin and list(doc["records"]) == KEYS, "different traces")
    return doc["records"]


async def collect(repo, pin, folder, sha, arm, keys):
    data = approved(repo, pin)
    records = load_traces(folder, pin, sha)
    root = folder/arm
    root.mkdir(mode=0o700, exist_ok=True)
    require(arm in ARMS and keys and all(k in KEYS for k in keys) and len(keys) == len(set(keys))
            and not any((root/k).exists() or (root/(k+".started")).exists() for k in keys), "repeated dispatch")
    before = monotonic_ns()
    async with eleven_model.session(arm) as (complete, session):
        for key in keys:
            case = cohort()[KEYS.index(key)]
            parent = data["controls"][key]["public"]["parent"]
            save(root/(key+".started"), dict(arm=arm, case=key, plan_sha256=pin, trace_sha256=sha,
                                              session_sha256=session["session_sha256"]))
            row = await agent.run(case, repo, records[key], parent, pin, root/key, complete, arm)
            print(arm, key, row["decision"]["status"], flush=True)
    session.update(keys=keys, elapsed_ms=(monotonic_ns()-before)//1_000_000)
    save(root/(session["session_sha256"]+".session"), session)


def ledger(folder, frozen):
    for arm in ARMS:
        root = folder/arm
        rows = [row for row in frozen["rows"] if row["arm"] == arm]
        base._ledger(root, rows)
        for session in frozen["sessions"]:
            if session["arm"] != arm:
                continue
            sid = session["session_sha256"]
            s.pair_batch._matching(root/(sid+".session"), session)
            for key in session["keys"]:
                s.pair_batch._matching(root/(key+".started"), dict(
                    arm=arm, case=key, plan_sha256=frozen["plan_sha256"],
                    trace_sha256=frozen["trace_sha256"], session_sha256=sid))


def sessions(frozen):
    index, ids = {}, set()
    for session in frozen["sessions"]:
        sid = session["session_sha256"]
        require(re.fullmatch("[a-f0-9]{64}", sid) and sid not in ids and session["keys"]
                and session["exited"] is session["removed"] is True, "unconfirmed model session")
        ids.add(sid)
        times = 0
        for key in session["keys"]:
            slot = session["arm"], key
            require(slot not in index and key in KEYS and slot[0] in ARMS, "reused slot")
            index[slot] = session
            times += frozen["rows"][10*ARMS.index(slot[0])+KEYS.index(key)]["elapsed_ms"]
        require(session["elapsed_ms"] >= times, "invalid session time")
    require(len(index) == 20 and len(frozen["rows"]) == 20, "incomplete paired batch")
    return index


def reconstruct(repo, data, pin, frozen, records, verify=False):
    require(frozen["plan_sha256"] == pin, "unbound batch")
    jobs, index = [], sessions(frozen)
    for arm in ARMS:
        seen = set()
        validate_controls(data["controls"], seen)
        for case in cohort():
            row = frozen["rows"][len(jobs)]
            key = case.key
            require(row["arm"] == arm and row["case"] == key and row["trace"] == records[key]
                    and all(e["turn"]["version"] == index[arm, key]["version"]
                            for e in row["events"] if "turn" in e), "wrong slot or version")
            parent = data["controls"][key]["public"]["parent"]
            task = case.inputs(repo)
            if verify and arm == ARMS[0]:
                actual = path_trace.capture(case, task, parent)
                require(actual["run_id"] != row["trace"]["run_id"] and all(
                    fingerprint(actual[k]) == fingerprint(row["trace"][k]) for k in actual
                    if k not in {"run_id", "duration_ms"}), "trace drift")

            def audit(request, event, diff, current=case):
                base._probe(current, repo, request, event, diff, verify)

            diff = agent.replay(task, parent, pin, row, seen, audit)
            require((row["decision"]["status"] == "proposed") == (diff is not None), "missing proposal")
            jobs.append((case, row, diff))
            if verify:
                print(arm, key, "public replay verified", flush=True)
    return jobs


def seal(repo, pin, folder, sha):
    data = approved(repo, pin)
    records = load_traces(folder, pin, sha)
    rows = [s._read(folder/arm/k/"row.json") for arm in ARMS for k in KEYS]
    runs = [s._read(path) for arm in ARMS for path in sorted((folder/arm).glob("*.session"))]
    frozen = dict(plan_sha256=pin, trace_sha256=sha, rows=rows, sessions=runs,
                  generation_ms=sum(t["elapsed_ms"] for t in rows))
    ledger(folder, frozen)
    reconstruct(repo, data, pin, frozen, records)
    save(folder/"frozen.json", frozen)
    return digest((folder/"frozen.json").read_bytes())


def judge(repo, pin, folder, batch, output):
    data = approved(repo, pin)
    frozen = s.pair_protocol.load_checked(folder / "frozen.json", batch)
    records = load_traces(folder, pin, frozen["trace_sha256"])
    jobs = reconstruct(repo, data, pin, frozen, records)
    ledger(folder, frozen)
    output.mkdir(mode=0o700)
    save(folder / "grading.json", dict(batch_sha256=batch))
    grades = []
    for case, row, diff in jobs:
        if diff is None:
            grades.append(None)
            continue
        grant = s.pair_batch.approval(final(row), agent.grant(batch, row["arm"]))
        save(output / (row["arm"]+"-"+case.key+".started"), grant)
        grade = assess(case, repo, row, diff, grant)
        save(output / (row["arm"]+"-"+case.key+".json"), grade)
        grades.append(grade)
    report = score(data, frozen, batch, grades)
    save(output / "report.json", report)
    return digest((output / "report.json").read_bytes())


def replay(repo, pin, folder, batch, report, verify):
    data = approved(repo, pin)
    frozen = s.pair_protocol.load_checked(folder / "frozen.json", batch)
    records = load_traces(folder, pin, frozen["trace_sha256"])
    jobs = reconstruct(repo, data, pin, frozen, records, verify)
    require(fingerprint(score(data, frozen, batch, report["grades"])) == fingerprint(report), "score drift")
    if verify:
        for (case, row, diff), grade in zip(jobs, report["grades"], strict=True):
            if diff is not None:
                assess(case, repo, row, diff, s.pair_batch.approval(final(row), agent.grant(batch, row["arm"])), grade)
    return report["summary"]


def per_arm(data, frozen, batch, grades, arm):
    seen, rows = set(), []
    validate_controls(data["controls"], seen)
    for case, row, grade in zip(cohort(), frozen["rows"], grades, strict=True):
        require(row["trace"]["run_id"] not in seen, "duplicate trace")
        seen.add(row["trace"]["run_id"])
        d = row["decision"]
        controls = data["controls"][case.key]
        attempts, events = d["attempts"], row["events"]
        calls = [e["turn"] for e in events if "turn" in e]
        probes = [e for e in events if "public" in e]
        tested = [x for x in attempts if x["probe"] is not None]
        reads = [e for e in events if e["stage"] == "read"]
        require(row["arm"] == arm and row["case"] == case.key and int(d["status"] != "off_scope") <= len(calls) <= 2 and len(reads) == 1
                and len(tested) == len(probes) <= 2 + agent.LIMIT
                and len({a["candidate_sha256"] for a in tested}) == len(tested)
                and len([a for a in attempts if a["origin"] == "operator"]) <= agent.LIMIT,
                "budget or duplicate violation")
        for i, (attempt, event) in enumerate(zip(tested, probes, strict=True), 1):
            public = event["public"]
            parent = controls["public"]["parent"]
            s.agent.validate_public(public, seen, parent)
            reason = s.agent.classify(parent, public)
            require(attempt["probe"] == i and attempt["reason"] == reason
                    and (reason == "public_pass") == (attempt["status"] == "proposed")
                    and (reason != "public_pass" or (event is events[-1] and attempt is attempts[-1])),
                    "wrong public decision")
        require((d["status"] == "proposed") == bool(grade)
                and (not grade or (events[-1]["stage"] == "probe" and grade["tree"] == probes[-1]["tree"]
                                   and attempts[-1]["status"] == "proposed")), "unbound judgment")
        outcome = s._grade(final(row), grade, batch, controls["fixed"], seen)
        used = {k: sum(t["usage"][k] for t in calls) for k in (
            "prompt_tokens", "completion_tokens", "total_tokens")}
        public_ms = sum(p["public"]["duration_ms"] for p in probes)
        model_ms = sum(t["elapsed_ms"] for t in calls)
        require(type(row["elapsed_ms"]) is int and row["elapsed_ms"] >= public_ms+model_ms,
                "impossible duration")
        cite = d["selected"] or {}
        rows.append(dict(arm=arm, case=case.key, repository=case.repository,
                         located=cite.get("path") == case.target and cite.get("symbol") == case.symbol,
                         selected=cite.get("symbol"), status=outcome, reason=d["reason"],
                         source=attempts[-1]["origin"] if grade else None,
                         executed_feedback=bool(attempts and attempts[0]["status"] == "public_failed"
                                                and any(e["stage"] == "correct" for e in events)),
                         first=attempts[0]["reason"] if attempts else d["reason"],
                         coordinated=any(len(a["operation"]) > 1 for a in tested if a["origin"] != "operator"),
                         model_calls=len(calls), mcp_calls=sum(len(e["proof"]) for e in reads),
                         public_runs=len(probes), encoding_ms=0, used_trace=d["used_trace"],
                         tracing_ms=row["trace"]["duration_ms"],
                         public_ms=public_ms, model_ms=model_ms, generation_ms=row["elapsed_ms"],
                         grade_ms=sum(t["duration_ms"] for k in ("after", "clean")
                                      for t in (grade or {}).get(k, [])), **used))
    successes = [r for r in rows if r["status"] == "passed"]
    sums = {k: sum(r[k] for r in rows) for k in ("model_calls", "mcp_calls", "public_runs", "prompt_tokens",
            "completion_tokens", "total_tokens", "encoding_ms", "tracing_ms", "model_ms", "public_ms",
            "generation_ms", "grade_ms")}
    summary = dict(tasks=len(rows), paid_calls=0, passed=len(successes), target_met=len(successes) >= 4,
                   by_source=dict(Counter(r["source"] for r in successes)),
                   statuses=dict(Counter(r["status"] for r in rows)),
                   traced=sum(r["used_trace"] for r in rows), located=sum(r["located"] for r in rows),
                   executed=sum(bool(r["public_runs"]) for r in rows),
                   executed_feedback=sum(r["executed_feedback"] for r in rows),
                   recovered_after_execution=sum(r["executed_feedback"] for r in successes),
                   model_only=sum(r["source"] in ("edit", "correct") for r in successes),
                   graded=sum(x is not None for x in grades), **sums)
    require(frozen["generation_ms"] >= summary["generation_ms"], "invalid batch time")
    return rows, summary


def score(data, frozen, batch, grades):
    runs = sessions(frozen)
    require(len(grades) == 20 and sum(r["elapsed_ms"] for r in frozen["rows"]) == frozen["generation_ms"],
            "incomplete grade or time")
    summary, full, seen = {}, [], set()
    validate_controls(data["controls"], seen)
    for i, arm in enumerate(ARMS):
        chunk = slice(i*10, (i+1)*10)
        group = frozen["rows"][chunk]
        rows, summary[arm] = per_arm(data, dict(frozen, rows=group), agent.grant(batch, arm), grades[chunk], arm)
        full.extend(rows)
        for r, grade in zip(group, grades[chunk], strict=True):
            ids = [e["public"]["run_id"] for e in r["events"] if e["stage"] == "probe"]
            ids.extend(x["receipt"]["effect_id"] for e in r["events"] if e["stage"] == "read" for x in e["proof"])
            ids.extend(x["run_id"] for phase in ("after", "clean") for x in (grade or {}).get(phase, []))
            if not i:
                ids.append(r["trace"]["run_id"])
            require(len(set(ids)) == len(ids) and seen.isdisjoint(ids), "duplicate receipt")
            seen.update(ids)
            for e in r["events"]:
                if "turn" in e:
                    t = e["turn"]
                    require(t["model"] == eleven_model.PROFILES[arm][1]
                            and t["version"] == runs[arm, r["case"]]["version"]
                            and t["sha256"] == fingerprint({k: v for k, v in t.items() if k != "sha256"}),
                            "different model")
    outcomes = dict(both=0, q8_only=0, r32_only=0, neither=0)
    for j, (q, r) in enumerate(zip(full[:10], full[10:], strict=True)):
        a, b = frozen["rows"][j], frozen["rows"][j+10]
        require(a["trace"] == b["trace"] and a["decision"]["selected"] == b["decision"]["selected"]
                and [e["input_sha256"] for e in a["events"] if e["stage"] in ("read", "edit")] ==
                    [e["input_sha256"] for e in b["events"] if e["stage"] in ("read", "edit")],
                "unequal initial conditions")
        qa, rb = q["status"] == "passed", r["status"] == "passed"
        outcomes["both" if qa and rb else "q8_only" if qa else "r32_only" if rb else "neither"] += 1
    summary["paired"] = outcomes
    return dict(batch_sha256=batch, grades=grades, rows=full, summary=summary)
