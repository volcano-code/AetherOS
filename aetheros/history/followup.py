"""Separate follow-up cohorts. Never overwrite or reclassify the original four runs."""

from . import adaptive as agent, study_v4 as s
from .admission import require
from .admit_runner import fingerprint
from .pilot_batch import save
from .snapshot import digest

ORIGINAL = "85bc405ba7433b2d1da824ceed9fd7dc8ca9f99b418ca3176defaa10c2b4a5e4"
ARCHIVE = "834d8a22ff53d6439f167c5c4edcc784fc6c544ed54a9773d088629ec13bd7b8"
KEYS = {"review": s.SCHEDULE, "reserve": ["K1", "K2"]}


def cases(mode):
    if mode == "review":
        return s.holdout.cohort()
    require(mode == "reserve", "unknown cohort")
    from . import reserve_cases
    return reserve_cases.cohort()


def validate(mode, controls, seen):
    require(set(controls) == set(KEYS[mode]), "wrong controls")
    for item in controls.values():
        for side in ("parent", "fixed"):
            s._runs(item[side], item["fixed"], seen)
            public = item["public"][side]
            s.agent.validate_public(public, seen, item["public"]["parent"])
            rows = [public, *item[side]]
            require(len({r["collection_sha256"] for r in rows}) == 3 and
                    all((r["matched"] == r["total"]) == (side == "fixed") for r in rows),
                    "invalid admission")


def policy(repo, mode, controls):
    original = s.approved_plan(repo, s.PUBLIC / "plan.json", ORIGINAL)
    validate(mode, controls, set())
    base = original["protocol"]
    protocol = {k: base[k] for k in ("model", "encoder", "limits", "backend_digest",
                "edit_budget", "mcp_image", "test_image")}
    extra = ["aetheros/history/" + name + ".py" for name in (*agent.SOURCES, "followup")]
    extra += ["scripts/aetheros_adaptive.py"]
    specs = [c.spec(repo) for c in cases(mode)]
    require([c["key"] for c in specs] == KEYS[mode], "unexpected cohort")
    if mode == "review":
        require(fingerprint(original["controls"]) == fingerprint(controls)
                and specs == base["cases"], "review mismatch")
    else:
        extra += [p.relative_to(s.ROOT).as_posix() for p in
                  (s.ROOT / "aetheros/history").glob("reserve*.py")]
        combined = specs + base["cases"]
        require(len({c["repository"] for c in specs}) == 2
                and len({c["fixed"]["commit"] for c in combined}) == len(combined)
                and len({(c["repository"], c["writable"]) for c in combined}) == len(combined),
                "not independent")
    return dict(**protocol, mode=mode, original=ORIGINAL,
                reuse_through_edit=ARCHIVE if mode == "review" else None,
                schedule=KEYS[mode], cases=specs, version="R4-09.2",
                source_sha256={p: digest((s.ROOT/p).read_bytes()) for p in sorted(set(s.SOURCES+extra))},
                design=dict(sampling="one trajectory per case including failure and abstention",
                            prompt="parent, public-only observations, no private grader feedback",
                            success="public pass and independent + regression pass twice from clean parent",
                            costs="additional calls/time only. Exclude reused retrieval, reads and turns.",
                            interpretation="post-hoc development" if mode == "review"
                            else "two fresh defects on known repositories; descriptive only"))


def archive(repo, mode):
    if mode == "reserve":
        return {}
    old = s.pair_protocol.load_checked(s.PUBLIC / "plan.json", ORIGINAL)
    batch = s.pair_protocol.load_checked(s.PUBLIC / "frozen.json", ARCHIVE)
    return {case.key: row for case, row, _ in s.reconstruct(repo, old, batch, ORIGINAL)}


def check_reuse(row, old):
    reused = agent.prefix_events(old) if old is not None else []
    require(type(row["reused"]) is int and row["reused"] == len(reused)
            and row["events"][:len(reused)] == reused
            and (not reused or old["index"] == row["index"]), "archive mismatch")


def ledger(folder, plan, rows):
    s.pair_batch._matching(folder / "policy.json", plan)
    for row in rows:
        path = folder / row["case"]
        s.pair_batch._matching(path / "proposal.json", row)
        s.pair_batch._matching(path / "encoding.json", row["index"])
        require(len(list(path.glob("*.started"))) == len(row["events"]) + 1, "unrecorded attempt")
        for i, event in enumerate(row["events"], 1):
            name = f"{i:02}-" + event["stage"]
            s.pair_batch._matching(path / (name + ".json"), event)
            started = {k: event[k] for k in ("stage", "input_sha256", "grant") if k in event}
            s.pair_batch._matching(path / (name + ".started"), started)


async def generate(repo, folder, plan, approved):
    folder.mkdir(mode=0o700)
    save(folder / "policy.json", plan)
    mode = plan["protocol"]["mode"]
    old = archive(repo, mode)
    rows = []
    for case in cases(mode):
        key = case.key
        parent = plan["controls"][key]["public"]["parent"]
        row = await agent.run(case, repo, parent, agent.binding(approved), folder/key, prefix=old.get(key))
        rows.append(row)
        print(key, [a["reason"] for a in row["proposal"]["attempts"]], flush=True)
    frozen = dict(plan_sha256=approved, rows=rows)
    ledger(folder, plan, rows)
    reconstruct(repo, plan, frozen, approved)
    save(folder / "frozen.json", frozen)
    return digest((folder / "frozen.json").read_bytes())


def reconstruct(repo, plan, frozen, approved, *, verify=False):
    require(frozen["plan_sha256"] == approved, "unbound batch")
    seen, jobs = set(), []
    mode = plan["protocol"]["mode"]
    validate(mode, plan["controls"], seen)
    old = archive(repo, mode)
    for case, row in zip(cases(mode), frozen["rows"], strict=True):
        key = case.key
        require(row["case"] == key, "unexpected order")
        parent = plan["controls"][key]["public"]["parent"]
        check_reuse(row, old.get(key))
        proposal, patches = agent.replay(key, case.inputs(repo), parent, agent.binding(approved), row, seen)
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
                    require(s.equivalent(result) == s.equivalent(event["public"]), "public observation drift")
        require(next(probes, None) is None, "unattributed probe")
        jobs.append((case, row, patches[-1] if proposal["attempts"][-1]["status"] == "proposed" else None))
    return jobs


def judge(repo, plan, approved, folder, batch, output):
    frozen = s.pair_protocol.load_checked(folder / "frozen.json", batch)
    jobs = reconstruct(repo, plan, frozen, approved)
    ledger(folder, plan, frozen["rows"])
    output.mkdir(mode=0o700)
    save(folder / "grading.json", dict(batch=batch))
    grades = []
    for case, row, patch in jobs:
        if patch is None:
            grades.append(None)
            continue
        final = s._final(row)
        grant = s.pair_batch.approval(final, batch)
        path = output / case.key
        save(path.with_suffix(".started"), grant)
        expected = final["proposal"]["candidate_sha256"]
        tree, module = case.apply(repo, patch, expected)
        require(tree == row["events"][-1]["tree"], "public tree mismatch")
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
    frozen = s.pair_protocol.load_checked(folder / "frozen.json", batch)
    jobs = reconstruct(repo, plan, frozen, approved, verify=verify)
    require(fingerprint(score(plan, frozen, batch, report["grades"])) == fingerprint(report),
            "score mismatch")
    if verify:
        for (case, row, patch), grade in zip(jobs, report["grades"], strict=True):
            if patch is None:
                continue
            _, native = case.judge_files(repo)
            expected = s._final(row)["proposal"]["candidate_sha256"]
            tree, module = case.apply(repo, patch, expected)
            require(tree == grade["tree"], "different tree")
            actual = case.assess(module, native)
            require(list(map(s.equivalent, actual)) == list(map(s.equivalent, grade["after"])),
                    "private observation drift")
    return report["summary"]


def score(plan, frozen, batch, grades):
    mode = plan["protocol"]["mode"]
    seen, rows = set(), []
    validate(mode, plan["controls"], seen)
    for key, row, grade in zip(KEYS[mode], frozen["rows"], grades, strict=True):
        parent = plan["controls"][key]["public"]["parent"]
        events = row["events"]
        attempts = row["proposal"]["attempts"]
        clocks = row["clocks"]
        require(row["case"] == key and 1 <= len(attempts) <= 2
                and len(events) == len(clocks) and sorted(clocks) == clocks
                and all(type(t) is int and 0 <= t <= row["elapsed_ms"] for t in clocks),
                "unexpected schedule or timing")
        for e in events:
            if "public" in e:
                s.agent.validate_public(e["public"], seen, parent)
        if grade:
            require(events[-1]["stage"] == "probe" and events[-1]["tree"] == grade["tree"]
                    and s.agent.classify(parent, events[-1]["public"]) == "public_pass",
                    "not the tested public candidate")
        status = s._grade(s._final(row), grade, batch, plan["controls"][key]["fixed"], seen)
        consumed = row["reused"]
        new = dict(row, events=events[consumed:])
        if consumed:
            new["index"] = dict(elapsed_ms=0)
        rows.append(dict(case=key, status=status,
                         first=status if len(attempts) == 1 else attempts[0]["status"],
                         route=row["proposal"].get("route", "stopped"),
                         reused_events=consumed, **s.measure(new, "final"),
                         grade_ms=sum(t["duration_ms"] for k in ("after", "clean")
                                      for t in (grade or {}).get(k, []))))
    summary = dict(mode=mode, tasks=len(rows), paid_calls=0,
                   first_passed=sum(r["first"] == "passed" for r in rows),
                   passed=sum(r["status"] == "passed" for r in rows),
                   executed_feedback=sum(r["first"] == "public_failed" for r in rows),
                   known_tokens=sum(r["usage"]["total_tokens"] or 0 for r in rows),
                   **{k: sum(r[k] for r in rows) for k in (
                       "attempts", "confirmed", "public_runs", "public_ms", "encoding_ms",
                       "elapsed_ms", "mcp_calls", "grade_ms")})
    return dict(batch_sha256=batch, grades=grades, rows=rows, summary=summary)
