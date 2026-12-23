"""Separate transfer cohort. Freeze before tracing. Never resume a started position."""
from collections import Counter
import re
from time import monotonic_ns

from . import path_agent as agent, path_claw, path_older, path_recent, path_search, path_trace
from . import study_v4 as s, ten_catalog as catalog, ten_model, ten_study as base
from .admission import require
from .admit_runner import fingerprint
from .pilot_batch import save
from .snapshot import digest
from .ten_study import assess, final

KEYS = [f"U{i:02}" for i in range(1, 11)]
PUBLIC = base.PUBLIC / "transfer"
SOURCES = base.SOURCES + ["scripts/aetheros_transfer.py"] + [
    "aetheros/history/path_" + name + ".py" for name in
    ("agent", "claw", "older", "recent", "trace", "search", "patch", "study")]


def cohort():
    cases = (*path_recent.cohort(), *path_older.cohort(), *path_claw.cohort())
    require([c.key for c in cases] == KEYS, "wrong order")
    return cases


def validate_controls(results, seen):
    require(set(results) == set(KEYS), "incomplete admissions")
    catalog.controls(dict(zip(catalog.KEYS, (results[k] for k in KEYS), strict=True)), seen)


def policy():
    return dict(version="R4-10.2", schedule=KEYS, source_sha256=catalog.sources(SOURCES),
                model=ten_model.profile(), image=s.PYTEST_IMAGE, backend=s.DockerTestBackend(s.PYTEST_IMAGE).digest,
                mcp=s.agent.evidence_read.locator.MCP_IMAGE,
                limits=dict(turns=2, reads=1, files=1, ranges=4, traces=1, operator_probes=path_search.LIMIT,
                            public_probes=path_search.LIMIT+2, retry=0, tokens_per_call=ten_model.LIMIT, paid_calls=0),
                design=dict(trial="fresh follow-up prompted by main localization failures; never pool scores",
                            scope="one parent reproduction module plus stubs; path is a strong file hint",
                            execution="trace public parent; static fallback; anchors; feedback; AST alternatives",
                            grade="seal all ten first; only the first public pass gets independent grading",
                            success="regression and independent checks on same tree twice; >=4/10 desired",
                            costs="one isolated session per position; trace and inference recorded separately"))


def build(repo, results):
    validate_controls(results, set())
    cases = cohort()
    old = list(catalog.cohort())
    past = b"\n".join(p.read_bytes() for p in (catalog.ROOT/"docs/evidence").glob("r[34]-0[1-9]/**/*.json")
                      if p.stat().st_size < 8_000_000)
    require(len({c.repository for c in cases}) == 2
            and len({c.fixed.commit for c in (*old, *cases)}) == 20
            and len({(c.repository, c.path, c.symbol) for c in (*old, *cases)}) == 20
            and all(c.fixed.commit.encode() not in past for c in cases), "reused defect")
    return dict(policy(), controls=results, tasks=[dict(c.spec(repo), symbol=c.symbol) for c in cases])


def approved(repo, pin):
    record = s.pair_protocol.load_checked(PUBLIC/"plan.json", pin)
    require(fingerprint(build(repo, record["controls"])) == fingerprint(record), "plan drift")
    return record


def ledger(folder, frozen):
    base._ledger(folder, frozen["rows"])
    for row in frozen["rows"]:
        key = row["case"]
        s.pair_batch._matching(folder/(key+".started"), dict(case=key, plan_sha256=frozen["plan_sha256"]))
        s.pair_batch._matching(folder/(key+".trace"), row["trace"])
        s.pair_batch._matching(folder/(key+".session"), frozen["sessions"][key])


async def collect(repo, pin, folder, key):
    data = approved(repo, pin)
    folder.mkdir(mode=0o700, exist_ok=True)
    case = cohort()[KEYS.index(key)]
    parent = data["controls"][key]["public"]["parent"]
    save(folder/(key+".started"), dict(case=key, plan_sha256=pin))
    trace = path_trace.capture(case, case.inputs(repo), parent)
    save(folder/(key+".trace"), trace)
    before = monotonic_ns()
    async with ten_model.session() as (complete, session):
        row = await agent.run(case, repo, trace, parent, pin, folder/key, complete)
    save(folder/(key+".session"), dict(session, elapsed_ms=(monotonic_ns()-before)//1_000_000))
    print(key, row["decision"]["status"], flush=True)


def reconstruct(repo, data, pin, frozen, verify=False):
    require(frozen["plan_sha256"] == pin and set(frozen["sessions"]) == set(KEYS), "unbound batch")
    seen, jobs = set(), []
    validate_controls(data["controls"], seen)
    for case, row in zip(cohort(), frozen["rows"], strict=True):
        session = frozen["sessions"][case.key]
        require(row["case"] == case.key and session["exited"] is True and session["removed"] is True
                and re.fullmatch("[a-f0-9]{64}", session["session_sha256"])
                and session["elapsed_ms"] >= row["elapsed_ms"] and session["session_sha256"] not in seen
                and all(e["turn"]["version"] == session["version"] for e in row["events"] if "turn" in e),
                "unconfirmed session")
        seen.add(session["session_sha256"])
        parent = data["controls"][case.key]["public"]["parent"]
        task = case.inputs(repo)
        if verify:
            actual = path_trace.capture(case, task, parent)
            require(actual["run_id"] != row["trace"]["run_id"] and all(
                fingerprint(actual[k]) == fingerprint(row["trace"][k]) for k in actual
                if k not in {"run_id", "duration_ms"}), "path drift")

        def audit(request, event, diff, current=case):
            base._probe(current, repo, request, event, diff, verify)

        diff = agent.replay(task, parent, pin, row, seen, audit)
        require((row["decision"]["status"] == "proposed") == (diff is not None), "missing proposal")
        jobs.append((case, row, diff))
    return jobs


def seal(repo, pin, folder):
    data = approved(repo, pin)
    rows = [s._read(folder/k/"row.json") for k in KEYS]
    sessions = {k: s._read(folder/(k+".session")) for k in KEYS}
    frozen = dict(plan_sha256=pin, rows=rows, sessions=sessions,
                  generation_ms=sum(t["elapsed_ms"] for t in sessions.values()))
    ledger(folder, frozen)
    reconstruct(repo, data, pin, frozen)
    save(folder/"frozen.json", frozen)
    return digest((folder/"frozen.json").read_bytes())


def judge(repo, pin, folder, batch, output):
    data = approved(repo, pin)
    frozen = s.pair_protocol.load_checked(folder / "frozen.json", batch)
    jobs = reconstruct(repo, data, pin, frozen)
    ledger(folder, frozen)
    output.mkdir(mode=0o700)
    save(folder / "grading.json", dict(batch_sha256=batch))
    grades = []
    for case, row, diff in jobs:
        if diff is None:
            grades.append(None)
            continue
        grant = s.pair_batch.approval(final(row), batch)
        save(output / (case.key+".started"), grant)
        grade = assess(case, repo, row, diff, grant)
        save(output / (case.key+".json"), grade)
        grades.append(grade)
    report = score(data, frozen, batch, grades)
    save(output / "report.json", report)
    return digest((output / "report.json").read_bytes())


def replay(repo, pin, folder, batch, report, verify):
    data = approved(repo, pin)
    frozen = s.pair_protocol.load_checked(folder / "frozen.json", batch)
    jobs = reconstruct(repo, data, pin, frozen, verify)
    require(fingerprint(score(data, frozen, batch, report["grades"])) == fingerprint(report), "score drift")
    if verify:
        for (case, row, diff), grade in zip(jobs, report["grades"], strict=True):
            if diff is not None:
                assess(case, repo, row, diff, s.pair_batch.approval(final(row), batch), grade)
    return report["summary"]


def score(data, frozen, batch, grades):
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
        require(row["case"] == case.key and int(d["status"] != "off_scope") <= len(calls) <= 2 and len(reads) == 1
                and len(tested) == len(probes) <= 2 + path_search.LIMIT
                and len({a["candidate_sha256"] for a in tested}) == len(tested)
                and len([a for a in attempts if a["origin"] == "operator"]) <= path_search.LIMIT,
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
        rows.append(dict(case=case.key, repository=case.repository,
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
    return dict(batch_sha256=batch, grades=grades, rows=rows, summary=summary)
