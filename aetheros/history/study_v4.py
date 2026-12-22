"""R4-09. Seal public feedback trajectories before opening independent checks."""
from collections import Counter

from aetheros.testing.backend import DockerTestBackend
from . import holdout_v4 as holdout, pair_batch, pair_protocol, repair_v4 as agent, study_v3
from .admission import require
from .admit_catalog import PYTEST_IMAGE
from .admit_runner import fingerprint
from .pilot_batch import save
from .pilot_review import equivalent
from .snapshot import digest
from .study_v2 import _grade, _read, _runs

ROOT = pair_protocol.ROOT
PUBLIC = ROOT / "docs/evidence/r4-09"
SCHEDULE = ["Q1", "Q2", "Q3", "Q4"]
SOURCES = sorted(set(study_v3.SOURCES + [
    *("aetheros/history/" + name + ".py" for name in
      ("study_v4", "repair_v4", "patch_v4", "exit_review", "holdout_v4")),
    *(p.relative_to(ROOT).as_posix() for p in (ROOT / "aetheros/history").glob("checks_v4*.py")),
    "scripts/aetheros_feedback.py",
]))


def policy(repo):
    cases = [c.spec(repo) for c in holdout.cohort()]
    old = {12166, 12595, 13147, 10362, 12882, 7085, 12719}
    require([c["key"] for c in cases] == SCHEDULE
            and sorted(Counter(c["repository"] for c in cases).values()) == [2, 2]
            and len({c["fixed"]["commit"] for c in cases}) == 4
            and all(c.get("pr") not in old for c in cases), "expected four fresh regressions")
    return dict(version="R4-09.1", schedule=SCHEDULE, cases=cases,
                source_sha256={p: digest((ROOT / p).read_bytes()) for p in SOURCES},
                model=agent.receipt_v2.policy(), encoder=agent.search_v3.profile(),
                edit_budget=agent.edit_turn.BUDGET.descriptor(),
                mcp_image=agent.evidence_read.locator.MCP_IMAGE, test_image=PYTEST_IMAGE,
                backend_digest=DockerTestBackend(PYTEST_IMAGE).digest,
                limits=dict(trials=1, top=agent.TOP, max_reads=agent.READS, turns=agent.LIMIT,
                            alternative=1, edited_files=1, network="none", paid_calls=0, retries=0),
                design=dict(first="first attempt including public verification",
                            final="same trajectory, at most one new hypothesis and revised edit",
                            feedback="parent and attempted public examples or structural refusals only",
                            private="after sealing, one approval per eligible final proposal",
                            pass_rule="public, regression, independent and matching clean retest",
                            denominator="all four tasks, including stops and unknown states",
                            costs="cumulative; use final only, do not sum the two stages",
                            interpretation="within-run change, not an independent A/B experiment"))


def validate_controls(controls, seen):
    require(set(controls) == set(SCHEDULE), "wrong controls")
    for record in controls.values():
        fixed = record["fixed"]
        public = record["public"]
        for side in ("parent", "fixed"):
            _runs(record[side], fixed, seen)
            agent.validate_public(public[side], seen, public["parent"])
            rows = [*record[side], public[side]]
            require(len({r["collection_sha256"] for r in rows}) == 3 and
                    all((r["matched"] == r["total"]) == (side == "fixed") for r in rows),
                    "bad admission")


def approved_plan(repo, path, approved):
    plan = pair_protocol.load_checked(path, approved)
    require(fingerprint(plan["protocol"]) == fingerprint(policy(repo)), "study changed")
    validate_controls(plan["controls"], set())
    return plan


def _prefix(folder, plan):
    pair_batch._matching(folder / "policy.json", plan)
    rows = []
    for key, case in zip(SCHEDULE, plan["protocol"]["cases"], strict=True):
        path = folder / key
        if not path.exists():
            break
        require(not path.is_symlink() and (path / "proposal.json").is_file(), "incomplete run, no retry")
        row = _read(path / "proposal.json")
        pair_batch._matching(path / "encoding.started", dict(revision=case["parent"]["commit"]))
        pair_batch._matching(path / "encoding.json", row["index"])
        for i, event in enumerate(row["events"], 1):
            require(event["stage"] in agent.STAGES, "invalid event")
            name = f"{i:02}-" + event["stage"]
            pair_batch._matching(path / (name + ".json"), event)
            started = {k: event[k] for k in ("stage", "input_sha256", "grant") if k in event}
            pair_batch._matching(path / (name + ".started"), started)
        require(len(list(path.glob("*.started"))) == len(row["events"]) + 1, "unrecorded attempt")
        rows.append(row)
    return rows


async def generate(repo, folder, plan, approved):
    if not folder.exists():
        folder.mkdir(mode=0o700)
        save(folder / "policy.json", plan)
    with pair_batch._lock(folder):
        rows = _prefix(folder, plan)
        require({p.name for p in folder.iterdir()} == {"policy.json", *(r["case"] for r in rows)},
                "unexpected or sealed batch")
        cases = {c.key: c for c in holdout.cohort()}
        for key in SCHEDULE[len(rows):]:
            parent = plan["controls"][key]["public"]["parent"]
            print(key, "start", flush=True)
            row = await agent.run(cases[key], repo, parent, approved, folder / key)
            rows.append(row)
            print(key, [a["status"] for a in row["proposal"]["attempts"]], flush=True)
        frozen = dict(plan_sha256=approved, rows=rows)
        require(fingerprint(_prefix(folder, plan)) == fingerprint(rows), "changed records")
        reconstruct(repo, plan, frozen, approved)
        save(folder / "frozen.json", frozen)
    return digest((folder / "frozen.json").read_bytes())


def _final(row):
    key = row["case"]
    slot = dict(id=key + "-final", case=key)
    return dict(slot=slot, proposal=row["proposal"]["attempts"][-1])


def reconstruct(repo, plan, frozen, approved, *, verify=False):
    require(frozen["plan_sha256"] == approved, "unbound batch")
    seen, jobs = set(), []
    validate_controls(plan["controls"], seen)
    for case, row in zip(holdout.cohort(), frozen["rows"], strict=True):
        key = case.key
        require(row["case"] == key, "unexpected order")
        parent = plan["controls"][key]["public"]["parent"]
        proposal, patches = agent.replay(key, case.inputs(repo), parent, approved, row, seen)
        require(fingerprint(proposal) == fingerprint(row["proposal"]), "proposal drift")
        probes = iter(e for e in row["events"] if e["stage"] == "probe")
        for decision, patch in zip(proposal["attempts"], patches, strict=True):
            if patch is None:
                continue
            event = next(probes)
            candidate = case.apply(repo, patch, decision["candidate_sha256"])
            if "failure" in event:
                require((candidate is None) == (event["failure"] == "apply_failed"), "changed failure")
            else:
                require(candidate and event["tree"] == candidate[0], "changed public tree")
                if verify:
                    result = case.probe(candidate[1])
                    require(equivalent(result) == equivalent(event["public"]), "public observation drift")
        require(next(probes, None) is None, "unattributed probe")
        jobs.append((case, row, patches[-1] if proposal["attempts"][-1]["status"] == "proposed" else None))
    return jobs


def judge(repo, plan, approved, folder, batch, output):
    frozen = pair_protocol.load_checked(folder / "frozen.json", batch)
    jobs = reconstruct(repo, plan, frozen, approved)
    require(fingerprint(_prefix(folder, plan)) == fingerprint(frozen["rows"]), "ledger mismatch")
    output.mkdir(mode=0o700)
    save(folder / "grading.json", dict(batch=batch))
    grades = []
    for case, row, patch in jobs:
        if patch is None:
            grades.append(None)
            continue
        final = _final(row)
        grant = pair_batch.approval(final, batch)
        path = output / case.key
        save(path.with_suffix(".started"), grant)
        expected = final["proposal"]["candidate_sha256"]
        tree, module = case.apply(repo, patch, expected)
        _, native = case.judge_files(repo)
        after = case.assess(module, native)
        clean = []
        if all(r["matched"] == r["total"] for r in after):
            fresh = case.apply(repo, patch, expected)
            require(fresh == (tree, module), "non-reproducible candidate")
            clean = case.assess(fresh[1], native)
        grade = dict(grant=grant, tree=tree, after=after, clean=clean)
        save(path.with_suffix(".json"), grade)
        grades.append(grade)
    report = score(plan, frozen, batch, grades)
    save(output / "report.json", report)
    return digest((output / "report.json").read_bytes())


def replay(repo, plan, approved, folder, batch, report, verify):
    frozen = pair_protocol.load_checked(folder / "frozen.json", batch)
    jobs = reconstruct(repo, plan, frozen, approved, verify=verify)
    require(fingerprint(score(plan, frozen, batch, report["grades"])) == fingerprint(report),
            "score mismatch")
    if verify:
        for (case, row, patch), grade in zip(jobs, report["grades"], strict=True):
            if patch is None:
                continue
            _, native = case.judge_files(repo)
            expected = _final(row)["proposal"]["candidate_sha256"]
            tree, module = case.apply(repo, patch, expected)
            require(tree == grade["tree"], "different tree")
            actual = case.assess(module, native)
            require(list(map(equivalent, actual)) == list(map(equivalent, grade["after"])),
                    "private observation drift")
    return report["summary"]


def measure(row, stage):
    events = row["events"]
    stop = next((i for i, e in enumerate(events) if e["stage"] == "rethink"), len(events))
    end = stop if stage == "first" else len(events)
    elapsed = row["elapsed_ms"] if end == len(events) else row["clocks"][end-1]
    calls = [e["turn"]["metrics"] if "turn" in e else e["error"]
             for e in events[:end] if e["stage"] not in ("probe", "read")]
    known = [m["usage"] for m in calls if m["usage"] is not None]
    times = [m["provider_ms"] for m in calls if m["provider_ms"] is not None]
    probes = [e["public"] for e in events[:end] if "public" in e]
    encoding = row["index"]["elapsed_ms"]
    probe_ms = sum(p["duration_ms"] for p in probes)
    require(all(type(t) is int and t >= 0 for t in [*times, encoding, elapsed])
            and sum(times) + encoding + probe_ms <= elapsed, "impossible latency")
    return dict(attempts=len(calls), confirmed=len(known), public_runs=len(probes),
                elapsed_ms=elapsed, encoding_ms=encoding, public_ms=probe_ms,
                mcp_calls=sum(len(e.get("proof", [])) for e in events[:end]),
                usage={k: sum(u[k] for u in known) if known else None for k in
                       ("prompt_tokens", "completion_tokens", "total_tokens")})


def score(plan, frozen, batch, grades):
    seen, rows = set(), []
    validate_controls(plan["controls"], seen)
    for key, row, grade in zip(SCHEDULE, frozen["rows"], grades, strict=True):
        events, attempts = row["events"], row["proposal"]["attempts"]
        require(row["case"] == key and 1 <= len(attempts) <= 2
                and sum(e["stage"] == "rethink" for e in events) == len(attempts)-1
                and len(events) == len(row["clocks"])
                and sorted(row["clocks"]) == row["clocks"]
                and all(type(t) is int and 0 <= t <= row["elapsed_ms"] for t in row["clocks"]),
                "unexpected case or time")
        controls = plan["controls"][key]
        for e in events:
            if "public" in e:
                agent.validate_public(e["public"], seen, controls["public"]["parent"])
        if grade:
            require(events[-1]["stage"] == "probe" and events[-1]["tree"] == grade["tree"]
                    and agent.classify(controls["public"]["parent"], events[-1]["public"]) == "public_pass",
                    "not the tested public candidate")
        status = _grade(_final(row), grade, batch, controls["fixed"], seen)
        first = status if len(attempts) == 1 else attempts[0]["status"]
        require(first != "proposed", "continued after public pass")
        rows.append(dict(case=key, first=dict(status=first, **measure(row, "first")),
                         final=dict(status=status, **measure(row, "final")),
                         feedback=len(attempts) == 2,
                         executed_feedback=attempts[0]["status"] == "public_failed",
                         grade_ms=sum(t["duration_ms"] for k in ("after", "clean")
                                      for t in (grade or {}).get(k, []))))
    summary = dict(tasks=len(rows), paid_calls=0,
                   feedback=sum(r["feedback"] for r in rows),
                   executed_feedback=sum(r["executed_feedback"] for r in rows),
                   recovered=sum(r["feedback"] and r["final"]["status"] == "passed" for r in rows),
                   grade_ms=sum(r["grade_ms"] for r in rows))
    for phase in ("first", "final"):
        group = [r[phase] for r in rows]
        summary[phase] = dict(passed=sum(r["status"] == "passed" for r in group),
                              statuses=dict(Counter(r["status"] for r in group)),
                              known_tokens=sum(r["usage"]["total_tokens"] or 0 for r in group),
                              **{k: sum(r[k] for r in group) for k in (
                                  "attempts", "confirmed", "public_runs", "public_ms", "encoding_ms",
                                  "elapsed_ms", "mcp_calls")})
    return dict(batch_sha256=batch, grades=grades, rows=rows, summary=summary)
