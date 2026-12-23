"""Post-run audit for the single T09 interruption. No model calls or retries.

The original protocol and all complete trajectories are immutable. Only the
T09 prefix has a different replay rule. Check the exact pending request, then
stop there, without ever accepting a response or a proposal for that position.
"""
import re

from . import ten_study as study
from .admission import require
from .admit_runner import fingerprint
from .pilot_batch import save
from .snapshot import digest

agent, catalog, s = study.agent, study.catalog, study.s
INTERRUPTED = "T09"
CONTINUED = "T10"


def _prefix(task, parent, pin, index, events, pending, seen):
    """Replay both receipts and regenerate the request whose reply is absent."""
    require([e["stage"] for e in events] == ["locate", "read"], "unexpected prefix")
    flow = agent.plan(INTERRUPTED, task, index, parent, pin)
    try:
        locate = next(flow)
        read = flow.send(agent.check(locate, events[0], parent, seen))
        edit = flow.send(agent.check(read, events[1], parent, seen))
        require(edit["stage"] == "edit" and pending == dict(stage="edit", input_sha256=fingerprint(edit)),
                "unbound pending edit")
    except StopIteration:
        raise ValueError("no pending edit") from None
    finally:
        flow.close()
    return dict(matches=agent.search_v3.replay(task, index, k=agent.TOP), selected=read["citation"],
                attempts=[], status="interrupted", reason="driver_exit_143")


def _observed(row):
    if row["case"] == INTERRUPTED:
        return row["events"][0]["turn"]["elapsed_ms"]
    return row["elapsed_ms"]


def _validate(frozen):
    require(set(frozen) == {"plan_sha256", "catalog_sha256", "termination", "continuation",
                            "generation_ms", "usage_is_lower_bound", "rows"}
            and frozen["catalog_sha256"] == study.CATALOG and frozen["usage_is_lower_bound"] is True
            and [r["case"] for r in frozen["rows"]] == catalog.KEYS, "wrong batch")
    stop, resume = frozen["termination"], frozen["continuation"]
    session = resume["session"]
    require(set(stop) == {"case", "stage", "driver_exit", "session_sha256", "version",
                          "state_before_removal", "removed"}
            and stop["case"] == INTERRUPTED and stop["stage"] == "edit"
            and type(stop["driver_exit"]) is int and stop["driver_exit"] == 143
            and stop["state_before_removal"] == "running" and stop["removed"] is True,
            "unexpected termination")
    require(set(resume) == {"case", "session", "generation_ms"} and resume["case"] == CONTINUED
            and set(session) == {"session_sha256", "version", "exited", "removed"}
            and session["exited"] is session["removed"] is True
            and re.fullmatch(r"\d+\.\d+\.\d+", session["version"]) and stop["version"] == session["version"]
            and stop["session_sha256"] != session["session_sha256"]
            and all(re.fullmatch("[a-f0-9]{64}", x["session_sha256"]) for x in (stop, session)),
            "unconfirmed continuation")
    for row in frozen["rows"]:
        interrupted = row["case"] == INTERRUPTED
        decision, events = row["decision"], row["events"]
        require(set(row) == {"case", "index", "decision", "events",
                             "pending" if interrupted else "elapsed_ms"}
                and (decision["status"] == "interrupted") == interrupted, "unexpected interruption")
        if interrupted:
            require([e["stage"] for e in events] == ["locate", "read"]
                    and set(events[0]) == {"stage", "input_sha256", "turn"}
                    and set(events[1]) == {"stage", "input_sha256", "proof"}
                    and set(row["pending"]) == {"stage", "input_sha256"} and row["pending"]["stage"] == "edit"
                    and re.fullmatch("[a-f0-9]{64}", row["pending"]["input_sha256"])
                    and decision["selected"] and decision["attempts"] == []
                    and decision["reason"] == "driver_exit_143", "invalid interruption")
        turns = [e["turn"] for e in events if "turn" in e]
        require(turns and all(t["version"] == session["version"] for t in turns)
                and type(_observed(row)) is int
                and _observed(row) >= sum(t["elapsed_ms"] for t in turns)
                + sum(e["public"]["duration_ms"] for e in events if "public" in e), "wrong session or duration")
    require(type(resume["generation_ms"]) is int
            and resume["generation_ms"] >= frozen["rows"][-1]["elapsed_ms"]
            and type(frozen["generation_ms"]) is int
            and frozen["generation_ms"] == sum(map(_observed, frozen["rows"])), "invalid time bound")


def _ledger(folder, frozen, sealed):
    names = {*catalog.KEYS, "started.json", "termination.json", "continuation.json"}
    if sealed:
        names.add("frozen.json")
        s.pair_batch._matching(folder / "frozen.json", frozen)
    require(not folder.is_symlink() and {p.name for p in folder.iterdir()} == names,
            "unexpected batch contents")
    s.pair_batch._matching(folder / "started.json", dict(plan_sha256=frozen["plan_sha256"],
                                                       catalog_sha256=frozen["catalog_sha256"]))
    for name in ("termination", "continuation"):
        s.pair_batch._matching(folder / (name+".json"), frozen[name])
    study._ledger(folder, [row for row in frozen["rows"] if row["case"] != INTERRUPTED])
    for row in frozen["rows"]:
        folder_case = folder / row["case"]
        interrupted = row["case"] == INTERRUPTED
        expected = {"03-edit.started" if interrupted else "row.json"}
        if interrupted:
            s.pair_batch._matching(folder_case / "03-edit.started", row["pending"])
        for i, event in enumerate(row["events"], 1):
            name = f"{i:02}-" + event["stage"]
            expected.update({name+".started", name+".json"})
            if event["stage"] == "read":
                expected.add(name+"/reads.sqlite")
            if interrupted:
                started = {k: event[k] for k in ("stage", "input_sha256")}
                s.pair_batch._matching(folder_case / (name+".started"), started)
                s.pair_batch._matching(folder_case / (name+".json"), event)
        children = list(folder_case.rglob("*"))
        require(not folder_case.is_symlink() and not any(p.is_symlink() for p in children)
                and {p.relative_to(folder_case).as_posix() for p in children if not p.is_dir()} == expected,
                "extra or missing dispatch")


def reconstruct(repo, data, pin, frozen, verify=False):
    _validate(frozen)
    require(frozen["plan_sha256"] == pin, "unbound plan")
    indices = s.pair_protocol.load_checked(study.PUBLIC / "retrieval.json", study.RETRIEVAL)
    seen, jobs = set(), []
    catalog.controls(data["controls"], seen)
    for case, row in zip(catalog.cohort(), frozen["rows"], strict=True):
        require(row["case"] == case.key and fingerprint(row["index"]) == fingerprint(indices[case.key]),
                "schedule or retrieval drift")
        parent = data["controls"][case.key]["public"]["parent"]
        task = case.inputs(repo)
        if case.key == INTERRUPTED:
            d = _prefix(task, parent, pin, row["index"], row["events"], row["pending"], seen)
            require(fingerprint(d) == fingerprint(row["decision"]), "changed interrupted decision")
            jobs.append((case, row, None))
            continue

        def audit(request, event, diff, current=case):
            study._probe(current, repo, request, event, diff, verify)

        diff = agent.replay(task, parent, pin, row, seen, audit)
        require((row["decision"]["status"] == "proposed") == (diff is not None), "missing proposal")
        jobs.append((case, row, diff))
    return jobs


def seal(repo, pin, folder):
    data = study.approved(repo, pin)
    indices = s.pair_protocol.load_checked(study.PUBLIC / "retrieval.json", study.RETRIEVAL)
    rows = []
    for case in catalog.cohort():
        path = folder / case.key
        require(not path.is_symlink(), "unexpected link")
        if case.key != INTERRUPTED:
            rows.append(s._read(path / "row.json"))
            continue
        events = [s._read(path / name) for name in ("01-locate.json", "02-read.json")]
        pending = s._read(path / "03-edit.started")
        parent, index = data["controls"][case.key]["public"]["parent"], indices[case.key]
        decision = _prefix(case.inputs(repo), parent, pin, index, events, pending, set())
        rows.append(dict(case=case.key, index=index, events=events, pending=pending, decision=decision))
    frozen = dict(plan_sha256=pin, catalog_sha256=study.CATALOG,
                  termination=s._read(folder / "termination.json"),
                  continuation=s._read(folder / "continuation.json"),
                  generation_ms=sum(map(_observed, rows)), usage_is_lower_bound=True, rows=rows)
    reconstruct(repo, data, pin, frozen)
    _ledger(folder, frozen, sealed=False)
    save(folder / "frozen.json", frozen)
    return digest((folder / "frozen.json").read_bytes())


def score(data, frozen, batch, grades):
    _validate(frozen)
    # Supply only the observed lower bound to the frozen scorer's arithmetic.
    # Never add elapsed_ms to the interrupted record or persist this projection.
    measured = [dict(row, elapsed_ms=_observed(row)) if row["case"] == INTERRUPTED else row
                for row in frozen["rows"]]
    report = study.score(data, dict(frozen, rows=measured), batch, grades)
    report["summary"].update(usage_is_lower_bound=True, pending_requests=1)
    return report


def judge(repo, pin, folder, batch, output):
    data = study.approved(repo, pin)
    frozen = s.pair_protocol.load_checked(folder / "frozen.json", batch)
    jobs = reconstruct(repo, data, pin, frozen)
    _ledger(folder, frozen, sealed=True)
    output.mkdir(mode=0o700)
    save(folder / "grading.json", dict(batch_sha256=batch))
    grades = []
    for case, row, diff in jobs:
        if diff is None:
            grades.append(None)
            continue
        grant = s.pair_batch.approval(study.final(row), batch)
        save(output / (case.key+".started"), grant)
        grade = study.assess(case, repo, row, diff, grant)
        save(output / (case.key+".json"), grade)
        grades.append(grade)
    save(output / "report.json", score(data, frozen, batch, grades))
    return digest((output / "report.json").read_bytes())


def replay(repo, pin, folder, batch, report, verify):
    data = study.approved(repo, pin)
    frozen = s.pair_protocol.load_checked(folder / "frozen.json", batch)
    jobs = reconstruct(repo, data, pin, frozen, verify)
    require(fingerprint(score(data, frozen, batch, report["grades"])) == fingerprint(report), "score drift")
    if verify:
        for (case, row, diff), grade in zip(jobs, report["grades"], strict=True):
            if diff is not None:
                study.assess(case, repo, row, diff, s.pair_batch.approval(study.final(row), batch), grade)
    return report["summary"]
