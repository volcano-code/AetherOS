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


def collect():
    data = results()
    records = {k: load(interviews.TARGET / (k + ".json")) for k in interviews.CARDS}
    return dict(data, practice=interviews.catalog(records, fingerprint(data)))
