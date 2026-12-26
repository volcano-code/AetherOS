"""Account for requests, static refusals and executions without exporting code or examples."""

from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint

from . import long_agent


def events(audit, incomplete=()):
    """Join each edit to its rejection or selected patch, then append rule trials.

    Static proposals are not executions. A failed trace does consume the run budget
    even though the statement solver omits it from the completed attempt list.
    """
    turns = audit["turns"]
    rejects = [f for f in audit["rejected"] if "strategy" in f]
    diagnostics = [f for f in audit["rejected"] if "strategy" not in f]
    attempts = audit["attempts"]
    selected = audit["selected"]
    require(len(turns) <= long_agent.ROUNDS + 1 and len(diagnostics) <= 1, "turn budget")
    require(
        selected is None or (attempts and selected == len(attempts) - 1),
        "selection must stop search",
    )
    accepted = selected is not None and attempts[selected]["origin"] == "model"
    require(len(rejects) + int(accepted) == max(0, len(turns) - 1), "missing edit outcome")
    out = []
    position = 0

    def bind_trial(row):
        nonlocal position
        require(position < len(attempts), "missing attempt")
        item = attempts[position]
        position += 1
        require(item["origin"] == row["origin"], "attempt attribution")
        failed = item["failed"]
        row.update(
            patch=item["patch"],
            executed="events" in item,
            failed=len(failed),
            regressed=len(item["regressed"]),
        )
        if failed:
            row["error"] = "wrong_result"
        require(bool(failed) == (row["error"] == "wrong_result"), "incorrect execution outcome")
        require(bool(failed) or selected == position - 1, "unselected success")

    for i, turn in enumerate(turns):
        require(
            turn["sha256"] == fingerprint({k: v for k, v in turn.items() if k != "sha256"}),
            "changed receipt",
        )
        row = dict(
            origin="model",
            round=i,
            stage="diagnose" if i == 0 else "edit" if i == 1 else "correct",
            request=turn["request_sha256"],
            receipt=turn["sha256"],
            usage=turn["usage"],
            elapsed_ms=turn["elapsed_ms"],
            executed=False,
            error=None,
        )
        if i == 0:
            if diagnostics:
                row["error"] = diagnostics[0]["error"]
        elif i <= len(rejects):
            rejection = rejects[i - 1]
            row.update(error=rejection["error"], strategy=rejection["strategy"])
            if row["error"] == "wrong_result":
                bind_trial(row)
            elif row["error"] == "incomplete_execution":
                row["executed"] = True
        else:
            bind_trial(row)
        out.append(row)
    model_runs = sum(e["executed"] for e in out)
    total = audit.get("runs", 0)
    require(0 <= model_runs <= total <= long_agent.MAX_RUNS, "execution budget")
    for i in range(model_runs, total):
        row = dict(origin="grammar", stage="rule", round=i - model_runs + 1, error=None)
        if i in incomplete:
            row.update(executed=True, error="incomplete_execution")
        else:
            bind_trial(row)
        out.append(row)
    require(position == len(attempts), "unused attempts")
    require(sum(e["executed"] for e in out) == total, "execution count")
    require(
        len({e["receipt"] for e in out if e["origin"] == "model"}) == len(turns),
        "duplicate model receipt",
    )
    return out


def counts(rows):
    model = [e for e in rows if e["origin"] == "model"]
    return dict(
        diagnostics=sum(e["stage"] == "diagnose" for e in model),
        edits=sum(e["stage"] in ("edit", "correct") for e in model),
        model_executions=sum(e["executed"] for e in model),
        rule_executions=sum(e["executed"] for e in rows if e["origin"] == "grammar"),
    )
