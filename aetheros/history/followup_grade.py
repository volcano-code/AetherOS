"""Grade the independent R4-06 follow-up once. A failed slot cannot cancel its peers."""

from pathlib import Path
from subprocess import TimeoutExpired

from . import pair_batch, pair_judge, pair_protocol, pair_score
from .admission import require
from .pilot_batch import save
from .snapshot import digest


def score(frozen, approved, grades):
    """Recount validated proposals and receipts, including every unconfirmed slot."""
    protocol, admission = pair_protocol.inputs()
    rows, seen = [], set()
    for slot, row, result in zip(pair_score.schedule(), frozen["results"], grades, strict=True):
        require(row["slot"] == slot, "unexpected follow-up order")
        prop = row.get("proposal")
        if prop is None:
            require(row["status"] == "unknown" and result is None, "test without a proposal")
            rows.append(dict(slot, status="unknown", located=False, applied=False,
                             calls=None, tokens=None, elapsed_ms=None))
            continue
        status, applied = prop["status"], False
        if status == "proposed":
            require(type(result) is dict and result.get("approval") == pair_batch.approval(row, approved),
                    "missing or altered approval")
            if result.get("receipt") is None:
                require(result.keys() == {"approval", "receipt", "error"}
                        and result["error"] in ("timeout", "execution_error"),
                        "unrecognized grading failure")
                status = "unknown"
            else:
                require(result.keys() == {"approval", "receipt"}, "unexpected grade fields")
                receipt = result["receipt"]
                status = pair_batch._check_grade(receipt, row, protocol, admission, seen)
                require(status == receipt["status"], "wrong test outcome")
                applied = receipt["applied"]
        else:
            require(result is None, "test without an edit")
        rows.append(dict(slot, status=status, located=prop["located"], applied=applied,
                         calls=prop["calls"], tokens=prop["usage"]["total_tokens"],
                         elapsed_ms=prop["elapsed_ms"]))
    return dict(rows=rows, summary=pair_score.summarize(rows))


def judge(repo, folder, approved, output):
    """Complete validation precedes any test or scripted approval. No retry or resume."""
    from .pair_followup import validate

    folder, output = Path(folder), Path(output)
    frozen, patches = validate(repo, folder, approved)
    protocol, admission = pair_protocol.inputs()
    jobs = list(zip(pair_score.schedule(), frozen["results"], patches, strict=True))
    for slot, row, patch in jobs:
        require(row["slot"] == slot, "unexpected follow-up order")
        prop = row.get("proposal")
        if prop and prop["status"] == "proposed":
            require(type(patch) is bytes and patch and digest(patch) == prop["patch_sha256"],
                    "changed candidate patch")
        else:
            require(patch is None, "unexpected patch")

    output.mkdir(mode=0o700)
    # Exclusive creation binds the attempt to this input, even with a new output path.
    save(folder / "grading.json", dict(batch=approved))
    grades = []
    for slot, row, patch in jobs:
        if patch is None:
            grades.append(None)
            continue
        grant = pair_batch.approval(row, approved)
        save(output / (slot["id"] + ".started"), grant)
        try:
            receipt = pair_judge.grade(key=slot["case"], repo=repo, patch=patch,
                                       candidate_sha256=row["proposal"]["candidate_sha256"],
                                       protocol=protocol, admission=admission)
        except Exception as exc:
            # Do not publish exception strings, local paths or process output.
            error = "timeout" if isinstance(exc, (TimeoutError, TimeoutExpired)) else "execution_error"
            result = dict(approval=grant, receipt=None, error=error)
        else:
            result = dict(approval=grant, receipt=receipt)
        save(output / (slot["id"] + ".json"), result)
        grades.append(result)
    report = dict(batch_sha256=approved, grades=grades, **score(frozen, approved, grades))
    save(output / "report.json", report)
    return report
