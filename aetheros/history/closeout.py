"""Reproduce the public results. Never read the workspace, a user session or trial forms."""

from . import blind_score, editor_diagnosis, interviews, model_gate, native_score, scorecard
from .admission import require
from .admit_runner import fingerprint
from .fourteen_score import same
from .twenty import load

PUBLIC_TRIAL = "39eae76dd1d583c196138fca5c86df3a1ac693d0a4e66f79493bc3cae99081f8"


def trial():
    snapshot = load(scorecard.EV / "trial/summary.json")
    require(fingerprint(snapshot) == PUBLIC_TRIAL, "different public trial snapshot")
    return snapshot


def native():
    plan = native_score.registration()
    result = native_score.recount()
    same(result, load(native_score.EV / "native-report.json"))
    rows = [
        dict(
            id=key,
            repo=row["name"],
            issue=plan["tickets"][key]["issue"],
            symbol=row["symbol"],
            stages=[row[k] for k in native_score.STAGES],
            public=row["public"],
            independent=row["independent"],
            independent_failures=row["independent_failures"],
            tokens=row["tokens"],
            ms=row["model_ms"],
            requests=row["requests"],
            revised=row["revised"],
            seconds=row["elapsed_s"],
            digest=row["digest"],
            reason=row["error"] or row["status"],
        )
        for key, row in result["rows"].items()
    ]
    return dict(metrics=result["metrics"], rows=rows)


def blind():
    data, plan, batch, answer = blind_score.open_seal()
    report = load(blind_score.EV / "report.json")
    blind_score.verify(data, plan, batch, answer, report)
    diagnostic = load(blind_score.EV / "diagnosis.json")
    same(diagnostic, editor_diagnosis.aggregate(answer, report, diagnostic["rows"]))
    return scorecard.controlled(data, batch, report)


def results():
    """Project only verified public fields, including the two previously disclosed patches."""
    decision = model_gate.lock(load(model_gate.EV / "readiness.json"))
    same(decision, load(model_gate.EV / "decision.json"))
    return dict(
        challenge=scorecard.challenge(),
        development=scorecard.development(),
        blind=blind(),
        native=native(),
        trial=trial(),
    )


def native_times(rows):
    """Keep action latency distinct from the scripted gap between two approvals."""
    walks = {row["id"]: load(native_score.EV / "native" / row["id"] / "walk.json") for row in rows}
    require(
        fingerprint(walks) == "e91b44cc5a6b0fec41ef19f29edd9947a7b268e44d896f1a5e50731ecc4e1ee8",
        "different browser sessions",
    )
    result = {}
    for key, walk in walks.items():
        timeline = []
        events = [(job["id"], step) for job in walk["jobs"] for step in job["timeline"]]
        for action, (identifier, step) in zip(walk["actions"], events, strict=True):
            same(
                [action["id"], action["action"], action["status"]],
                [identifier, step["action"], step["outcome"]],
            )
            timeline.append(
                {k: step[k] for k in ("action", "outcome", "elapsed_ms", "waiting_ms", "stages")}
            )
        result[key] = timeline
    return result


def development_times():
    """Only expose durations after verifying all three modes and the sealed outcomes."""
    from . import development_latency as latency

    folder = scorecard.EV.parent / "r4-23/latency"
    _, batch = latency.fixed()
    runs = {k: load(folder / (k + ".json")) for k in latency.TASKS}
    result = latency.summarize(batch, runs)
    same(result, load(folder / "summary.json"))
    return {
        mode: dict(
            wall=[runs[k][mode]["wall_ms"] for k in latency.TASKS],
            **{key: row[key] for key in ("elapsed", "estimated", "review", "review_estimated")},
        )
        for mode, row in result["modes"].items()
    }


def attach_diagnosis(blind_rows):
    """Keep the post-disclosure comparison out of the task inputs and interview snapshot."""
    archived = load(blind_score.EV / "diagnosis.json")
    require(
        fingerprint(archived) == "6fdaa2aa9ff6ee441326ea8b5dbdcfcd7d01b1e26206876828d9a0055904ca76",
        "changed reference analysis",
    )
    for row in blind_rows["rows"]:
        case = archived["rows"][row["id"]]
        row["reference"] = dict(result=case["result"], errors=case["failures"])
    blind_rows["diagnosis"] = archived["counts"]


def collect():
    data = results()
    records = {k: load(interviews.TARGET / (k + ".json")) for k in interviews.CARDS}
    practice = interviews.catalog(records, fingerprint(data))
    attach_diagnosis(data["blind"])
    rows = data["native"]["rows"]
    times = native_times(rows)
    for row in rows:
        row["timeline"] = times[row["id"]]
    return dict(data, practice=practice, timing=development_times())
