"""Read only the bundled public repair replay. No queue, checkout, model or test runner."""

from hashlib import sha256
from importlib.resources import files
import json
import re

from aetheros.approvals import ApprovalError


DATA_SHA256 = "4fe0cbda09e9fadf1d47bfd34a150bd67ff05e9cc99a49878608ebba10fa2bb7"
_TESTED = {"passed", "regression_failed", "native_failed", "independent_failed", "recheck_failed"}


def _require(ok):
    if not ok:
        raise ValueError("inconsistent replay")


def _scores(rows):
    _require(type(rows) is list)
    if not rows:
        return []
    _require(len(rows) == 2 and rows[0]["suite"] in ("native", "regression")
             and rows[1]["suite"] == "independent")
    for r in rows:
        _require(type(r["matched"]) is int and type(r["total"]) is int
                 and 0 <= r["matched"] <= r["total"] and r["total"] > 0)
    return [{k: r[k] for k in ("suite", "matched", "total")} for r in rows]


def _steps(records):
    """Only the public timeline fields may reach the workbench."""
    _require(type(records) is list)
    steps = []
    for step in records:
        _require(type(step) is dict and type(step["label"]) is str and step["label"].strip()
                 and type(step["text"]) is str)
        code = step.get("code")
        _require(code is None or type(code) is str)
        steps.append(dict(label=step["label"], text=step["text"], code=code))
    return steps


def _stage(run):
    after, clean = _scores(run["after"]), _scores(run["clean"])
    ids = [r["run_id"] for r in run["after"] + run["clean"] if "run_id" in r]
    _require(all(type(key) is str and key.strip() for key in ids) and len(ids) == len(set(ids)))
    status = run["status"]
    _require(type(status) is str and re.fullmatch("[a-z_]{1,64}", status))
    if not after:
        _require(status not in _TESTED and not clean)
    elif failure := next((r for r in after if r["matched"] < r["total"]), None):
        _require(not clean and status == failure["suite"] + "_failed")
    else:
        # A successful repair needs both suites on two copies of the same patch.
        # Compare all recorded observations, never just the reported pass count.
        def stable(rows):
            return [{k: v for k, v in r.items() if k not in ("duration_ms", "run_id")} for r in rows]
        same = stable(run["after"]) == stable(run["clean"])
        _require(status == ("passed" if same else "recheck_failed"))
    _require(type(run["elapsed_ms"]) is int and run["elapsed_ms"] >= 0)
    tokens = run["tokens"]
    _require(tokens is None or type(tokens) is int and tokens >= 0)
    _require(type(run["label"]) is str and type(run["selected"]) is str)
    return dict(arm=run["arm"], label=run["label"], status=status, selected=run["selected"],
                elapsed_ms=run["elapsed_ms"], tokens=tokens, steps=_steps(run["steps"]),
                after=after, clean=clean)


def _read():
    return files("aetheros.workbench").joinpath("repair_runs.json").read_bytes()


def replay(*, recount=False):
    """Recheck the pin and rebuild pass counts and cumulative costs on every request."""
    try:
        raw = _read()
        _require(sha256(raw).hexdigest() == DATA_SHA256)
        data = json.loads(raw)
        _require(data["version"] == "R4-09" and re.fullmatch("[0-9a-f]{64}", data["index_sha256"]))
        cases = []
        for i, case in enumerate(data["cases"], 1):
            _require(case["key"] == f"Q{i}" and all(type(case[k]) is str and case[k].strip()
                     for k in ("repo", "title", "issue")))
            first, final = map(_stage, case["runs"])
            _require((first["arm"], final["arm"]) == ("A", "B")
                     and first["elapsed_ms"] <= final["elapsed_ms"])
            if first["tokens"] is not None and final["tokens"] is not None:
                _require(first["tokens"] <= final["tokens"])
            cases.append(dict(key=case["key"], title=case["title"], repo=case["repo"],
                              issue=case["issue"], runs=[first, final]))
        _require(1 <= len(cases) <= 64)
        totals = {}
        for i, arm in enumerate("AB"):
            runs = [case["runs"][i] for case in cases]
            tokens = [r["tokens"] for r in runs]
            totals[arm] = dict(passed=sum(r["status"] == "passed" for r in runs),
                               total=len(runs), elapsed_ms=sum(r["elapsed_ms"] for r in runs),
                               tokens=None if None in tokens else sum(tokens))
        result = dict(version=data["version"], data_sha256=DATA_SHA256,
                      index_sha256=data["index_sha256"], totals=totals)
        # Supplemental observations have no arm, eligible submission or score.
        # Check them on both routes, and display them only in the full replay.
        extra = {}
        if "review" in data:
            review = data["review"]
            _require(type(review) is dict and review.keys() == {case["key"] for case in cases})
            extra["review"] = {key: _steps(steps) for key, steps in review.items()}
        for group in ("synthetic", "fault"):
            if group in data:
                extra[group] = _steps(data[group])
        if "reserve" in data:
            _require(type(data["reserve"]) is dict and set(data["reserve"]) == {"K1", "K2"})
            extra["reserve"] = {k: _steps(data["reserve"][k]) for k in ("K1", "K2")}
        if not recount:
            result["cases"] = cases
            result.update(extra)
        return result
    except (ValueError, TypeError, KeyError, OSError, RecursionError, IndexError):
        raise ApprovalError("repair_replay_unavailable", 503) from None
