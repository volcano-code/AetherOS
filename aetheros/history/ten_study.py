"""Freeze policy, then collect, seal, grade and independently replay the ten positions."""
from collections import Counter
import re
from time import monotonic_ns

from . import study_v4 as s, ten_agent as agent, ten_catalog as catalog, ten_model
from .admission import require
from .admit_runner import fingerprint
from .pilot_batch import save
from .snapshot import digest

CATALOG = "d267ad8cce5de3d5021c320f45f765459c28417a88478375d009b174a8d519cb"
RETRIEVAL = "6a4149d3e89c2aa543a08f0757f24cc121f9231eeba0fb40d233073dabb61765"
SOURCES = catalog.FILES + ["scripts/aetheros_ten.py"] + [
    "aetheros/history/" + p + ".py" for p in (
        "ten_study", "ten_agent", "ten_model", "ten_worker", "ten_patch", "ten_alternatives",
        "contract_edit", "patch_refine", "delegate_edit", "counterexample", "adaptive", "followup")]
PUBLIC = catalog.PUBLIC


def policy():
    return dict(version="R4-10.1", catalog_sha256=CATALOG, schedule=catalog.KEYS,
                retrieval_sha256=RETRIEVAL, source_sha256=catalog.sources(SOURCES), model=ten_model.profile(),
                encoder=agent.search_v3.profile(), mcp=s.agent.evidence_read.locator.MCP_IMAGE,
                image=s.PYTEST_IMAGE, backend=s.DockerTestBackend(s.PYTEST_IMAGE).digest,
                limits=dict(top=agent.TOP, turns=agent.TURNS, max_ranges=agent.patch.MAX_CHANGES,
                            operator_probes=agent.operators.BUDGET, public_probes=agent.PROBES,
                            reads=1, files=1, retry=0, tokens_per_call=ten_model.LIMIT, paid_calls=0),
                design=dict(trial="one blind trajectory per position, failures count",
                            scope="rank 5 parent modules, read 1 function, host checks writable file",
                            execution="model edit, one feedback turn, then bounded AST alternatives",
                            grade="first public pass only, after sealing all ten. No private feedback",
                            success="same tree, all regression + independent tests pass twice",
                            costs="model prompt+completion; encoding and generation separate from judging",
                            previous="R4-09 K1/K2 are development data only",
                            target="at least four of ten. Report model-only and operator-assisted separately"))


def approved(repo, pin):
    protocol = s.pair_protocol.load_checked(PUBLIC / "plan.json", pin)
    require(fingerprint(protocol) == fingerprint(policy()), "strategy changed")
    return catalog.checked(repo, PUBLIC, CATALOG)


def _ledger(folder, rows):
    for row in rows:
        path = folder / row["case"]
        require(not path.is_symlink() and len(list(path.glob("*.started"))) == len(row["events"]),
                "unrecorded dispatch")
        s.pair_batch._matching(path / "row.json", row)
        for i, event in enumerate(row["events"], 1):
            name = f"{i:02}-" + event["stage"]
            started = {k: event[k] for k in ("stage", "input_sha256")}
            s.pair_batch._matching(path / (name+".started"), started)
            s.pair_batch._matching(path / (name+".json"), event)


def _probe(case, repo, request, event, diff, verify):
    require(digest(diff) == request["proposal"]["patch_sha256"]
            and request["grant"]["status"] == "approved", "wrong public approval")
    tree, module = case.apply(repo, diff, request["proposal"]["candidate_sha256"])
    require(tree == event["tree"] and digest(module) == request["proposal"]["candidate_sha256"],
            "public tree drift")
    if verify:
        actual = case.probe(module)
        require(s.equivalent(actual) == s.equivalent(event["public"]), "public drift")


def reconstruct(repo, data, pin, frozen, verify=False):
    require(frozen["plan_sha256"] == pin and frozen["catalog_sha256"] == CATALOG, "unbound batch")
    seen, jobs = set(), []
    catalog.controls(data["controls"], seen)
    indices = s.pair_protocol.load_checked(PUBLIC / "retrieval.json", RETRIEVAL)
    session = frozen["session"]
    require(session["exited"] is True and session["removed"] is True
            and re.fullmatch("[a-f0-9]{64}", session["session_sha256"]), "unconfirmed session")
    for case, row in zip(catalog.cohort(), frozen["rows"], strict=True):
        require(case.key == row["case"] and row["index"] == indices[case.key]
                and all(e["turn"]["version"] == session["version"] for e in row["events"] if "turn" in e),
                "schedule or session drift")
        parent = data["controls"][case.key]["public"]["parent"]

        def audit(request, event, diff, current=case):
            _probe(current, repo, request, event, diff, verify)

        diff = agent.replay(case.inputs(repo), parent, pin, row, seen, audit)
        require((row["decision"]["status"] == "proposed") == (diff is not None), "missing proposal")
        jobs.append((case, row, diff))
    return jobs


async def generate(repo, indices, folder, pin):
    data = approved(repo, pin)
    cases = catalog.cohort()
    indices = {c.key: s._read(indices / (c.key+".json")) for c in cases}
    require(indices == s.pair_protocol.load_checked(PUBLIC / "retrieval.json", RETRIEVAL),
            "not the frozen retrieval records")
    for c in cases:
        agent.search_v3.replay(c.inputs(repo), indices[c.key])
    folder.mkdir(mode=0o700)
    save(folder / "started.json", dict(plan_sha256=pin, catalog_sha256=CATALOG))
    rows = []
    start = monotonic_ns()
    async with ten_model.session() as (complete, session):
        for case in cases:
            key = case.key
            parent = data["controls"][key]["public"]["parent"]
            row = await agent.run(case, repo, indices[key], parent, pin, folder/key, complete)
            rows.append(row)
            print(key, row["decision"]["status"], flush=True)
    frozen = dict(plan_sha256=pin, catalog_sha256=CATALOG, session=session,
                  generation_ms=(monotonic_ns()-start)//1_000_000, rows=rows)
    _ledger(folder, rows)
    reconstruct(repo, data, pin, frozen)
    save(folder / "frozen.json", frozen)
    return digest((folder / "frozen.json").read_bytes())


def final(row):
    d = row["decision"]
    proposal = d["attempts"][-1] if d["status"] == "proposed" else dict(status=d["status"])
    return dict(slot=dict(case=row["case"], id=row["case"]+"-final"), proposal=proposal)


def assess(case, repo, row, diff, grant, recorded=None):
    require(grant["status"] == "approved", "missing approval")
    _, native = case.judge_files(repo)
    event = row["events"][-1]
    proposal = final(row)["proposal"]
    require(event["stage"] == "probe" and digest(diff) == proposal["patch_sha256"],
            "not final public edit")
    grade = dict(grant=grant, tree=event["tree"], after=[], clean=[])
    for phase in ("after", "clean"):
        tree, module = case.apply(repo, diff, proposal["candidate_sha256"])
        require(tree == grade["tree"] and digest(module) == proposal["candidate_sha256"],
                "different private candidate")
        runs = case.assess(module, native)
        if recorded is not None:
            before = recorded[phase]
            require(list(map(s.equivalent, before)) == list(map(s.equivalent, runs))
                    and all(x["run_id"] != y["run_id"] for x, y in zip(before, runs, strict=True)),
                    "independent test drift")
        grade[phase] = runs
        if not all(x["matched"] == x["total"] for x in runs):
            break
    return grade


def judge(repo, pin, folder, batch, output):
    data = approved(repo, pin)
    frozen = s.pair_protocol.load_checked(folder / "frozen.json", batch)
    jobs = reconstruct(repo, data, pin, frozen)
    _ledger(folder, frozen["rows"])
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
    catalog.controls(data["controls"], seen)
    for case, row, grade in zip(catalog.cohort(), frozen["rows"], grades, strict=True):
        d = row["decision"]
        controls = data["controls"][case.key]
        attempts, events = d["attempts"], row["events"]
        calls = [e["turn"] for e in events if "turn" in e]
        probes = [e for e in events if "public" in e]
        tested = [x for x in attempts if x["probe"] is not None]
        reads = [e for e in events if e["stage"] == "read"]
        require(row["case"] == case.key and 1 <= len(calls) <= agent.TURNS and len(reads) <= 1
                and len(tested) == len(probes) <= agent.PROBES
                and len({a["candidate_sha256"] for a in tested}) == len(tested)
                and len([a for a in attempts if a["origin"] == "operator"]) <= agent.operators.BUDGET,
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
                         public_runs=len(probes), encoding_ms=row["index"]["elapsed_ms"],
                         public_ms=public_ms, model_ms=model_ms, generation_ms=row["elapsed_ms"],
                         grade_ms=sum(t["duration_ms"] for k in ("after", "clean")
                                      for t in (grade or {}).get(k, [])), **used))
    successes = [r for r in rows if r["status"] == "passed"]
    sums = {k: sum(r[k] for r in rows) for k in ("model_calls", "mcp_calls", "public_runs", "prompt_tokens",
            "completion_tokens", "total_tokens", "encoding_ms", "model_ms", "public_ms",
            "generation_ms", "grade_ms")}
    summary = dict(tasks=len(rows), paid_calls=0, passed=len(successes), target_met=len(successes) >= 4,
                   by_source=dict(Counter(r["source"] for r in successes)),
                   statuses=dict(Counter(r["status"] for r in rows)),
                   located=sum(r["located"] for r in rows),
                   executed=sum(bool(r["public_runs"]) for r in rows),
                   executed_feedback=sum(r["executed_feedback"] for r in rows),
                   recovered_after_execution=sum(r["executed_feedback"] for r in successes),
                   model_only=sum(r["source"] in ("edit", "correct") for r in successes),
                   graded=sum(x is not None for x in grades), **sums)
    require(frozen["generation_ms"] >= summary["generation_ms"], "invalid batch time")
    return dict(batch_sha256=batch, grades=grades, rows=rows, summary=summary)
