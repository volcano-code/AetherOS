"""One offline, paired run over every public development task.

Keep a crash-readable, redacted checkpoint. A completed file is replayable
without Docker. A digest detects accidental changes, it is not a signature.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile
from time import monotonic_ns
from uuid import UUID

from aetheros.ledger.models import canonical_json
from aetheros.testing.backend import DockerTestBackend

from .catalog import TASKS
from .oracle import grade

_FINAL = {"passed", "exhausted", "denied", "timed_out", "unknown", "blocked", "failed",
          "rejected", "invalid", "output_limit"}
_REASONS = {None, "input_budget", "preflight_failed", "dispatch_denied", "unconfirmed", "deadline",
            "assertion_mismatch", "proposal_rejected", "provider_policy", "dispatch_count",
            "unauthorized_dispatch", "invalid_transition", "proposal_not_admitted", "unknown_task",
            "edit_failed", "unknown", "denied", "interrupted", "bad_record",
            *("development_" + status for status in _FINAL)}
_DIGESTS = {"edit_receipt", "test_receipt", "source_sha256", "snapshot_digest", "evidence_digest"}
_CALLS = {"edit_calls", "test_calls", "unauthorized_dispatches"}
_TIMES = ("proposal_ms", "approval_ms", "edit_ms", "test_ms")
_USAGE = {"total_tokens", "estimated_micro_usd", "live_attempts", "provider_attempts"}
_ROUND = {"round", "task_id", "proposal_status", "response_received", "outcome", "test_status",
          "feedback_codes", *_DIGESTS, *_TIMES, *_CALLS, *_USAGE}
_TRIAL = {"rounds", "started", "reason", "status", "base_commit"}
_ORACLE_CODES = {"command_disagrees", "missing_or_invalid_observations", "backend_unavailable",
                 "snapshot_unverified", "host_io_failure", "unbound_result", "oom", "deadline_exceeded",
                 "output_limit_exceeded", "create_unconfirmed", "container_configuration_rejected",
                 "start_unconfirmed", "container_state_unconfirmed", "cleanup_unconfirmed",
                 "backend_control_failed", "oracle_unavailable", "assertion_mismatch", "all_matched"}


def _require(value):
    if not value:
        raise ValueError("invalid offline batch evidence")


def _count(value):
    return type(value) is int and 0 <= value < 2**53


def _hex(value, size=64):
    return type(value) is str and re.fullmatch("[a-f0-9]{%d}" % size, value)


def _uuid(value):
    return type(value) is str and len(value) == 36 and str(UUID(value)) == value


def _digest(data):
    return sha256(canonical_json(data).encode()).hexdigest()


def _validate_trial(task, trial):
    """Whitelist the adapter projection before any progress reaches disk."""
    _require(type(trial) is dict and set(trial) == _TRIAL and type(trial["started"]) is bool
             and trial["status"] in _FINAL | {"not_started", "running"} and trial["reason"] in _REASONS
             and (trial["base_commit"] is None or _hex(trial["base_commit"], 40)))
    rounds = trial["rounds"]
    _require(type(rounds) is list and len(rounds) <= 2)
    for n, r in enumerate(rounds, 1):
        _require(type(r) is dict and set(r) == _ROUND and type(r["round"]) is int and r["round"] == n
                 and _uuid(r["task_id"]) and all(r[k] is None or _hex(r[k]) for k in _DIGESTS)
                 and all(_count(r[k]) for k in _CALLS)
                 and all(r[k] is None or _count(r[k]) for k in (*_TIMES, *_USAGE))
                 and r["proposal_status"] in {None, "reserved", "accepted", "rejected", "unknown"}
                 and r["outcome"] in _FINAL | {None, "repairable"}
                 and r["test_status"] in _FINAL | {None}
                 and (r["response_received"] is None or type(r["response_received"]) is bool))
        codes = r["feedback_codes"]
        _require(type(codes) is list and len(codes) == len(set(codes))
                 and set(codes) <= set(task.development_codes))
        if n == 2:
            first = rounds[0]
            _require(first["outcome"] == "repairable" and first["test_status"] == "failed"
                     and first["evidence_digest"] and first["source_sha256"] and first["feedback_codes"])
    _require(trial["started"] == bool(rounds and rounds[0]["proposal_status"] is not None))


def _advance(previous, current):
    # Never accept a shorter progress report or forget an already consumed slot.
    old, new = previous["rounds"], current["rounds"]
    _require(len(new) >= len(old) and (not previous["started"] or current["started"]))
    if previous["base_commit"]:
        _require(previous["base_commit"] == current["base_commit"])
    for a, b in zip(old, new):
        _require(a["task_id"] == b["task_id"] and all(a[k] <= b[k] for k in _CALLS))
        _require(not a["proposal_status"] or b["proposal_status"])
        if a["proposal_status"] not in {None, "reserved"}:
            _require(a["proposal_status"] == b["proposal_status"])
        for key in (*_DIGESTS, *_USAGE, "test_status", "outcome", "response_received"):
            _require(a[key] is None or a[key] == b[key])


def _check_score(task, record, score, backend_digest):
    if score is None:
        return
    _require(type(score) is dict and score["reason"] in _ORACLE_CODES)
    if set(score) == {"reason", "status"}:
        _require(score["status"] == "blocked" and score["reason"] in {
            "oracle_unavailable", "snapshot_unverified", "unbound_result",
        })
        return
    _require(set(score) == {"status", "reason", "total", "matched", "source_sha256", "suite_sha256",
                            "backend_digest", "run_id", "duration_ms"}
             and score["source_sha256"] == record["source_sha256"]
             and score["suite_sha256"] == task.manifest()["oracle_sha256"]
             and score["backend_digest"] == backend_digest and _uuid(score["run_id"])
             and _count(score["total"]) and score["total"] == len(task.independent.outcomes)
             and (score["duration_ms"] is None or _count(score["duration_ms"])))
    if score["status"] in {"passed", "failed"}:
        passed = score["status"] == "passed"
        _require(_count(score["matched"]) and score["matched"] <= score["total"]
                 and passed == (score["matched"] == score["total"])
                 and score["reason"] == ("all_matched" if passed else "assertion_mismatch"))
    else:
        _require(score["status"] in {"blocked", "invalid"} and score["matched"] is None)


def _score(root, task, record, backend, grader):
    try:
        path = root / ("frozen-%d.py" % record["round"])
        if path.is_symlink() or path.stat().st_size > 16384:
            raise ValueError
        source = path.read_bytes()
        if sha256(source).hexdigest() != record["source_sha256"]:
            raise ValueError
    except (OSError, ValueError):
        return {"status": "blocked", "reason": "snapshot_unverified"}
    try:
        result = grader(task, source.decode(), backend)
        score = result.to_dict()
        _require(score.pop("task") == task.slug and score.pop("suite") == "independent"
                 and not score.pop("feedback_codes"))
        _check_score(task, record, score, backend.digest)
        return score
    except (ValueError, TypeError, KeyError, AttributeError):
        return {"status": "blocked", "reason": "unbound_result"}
    except Exception:
        return {"status": "blocked", "reason": "oracle_unavailable"}


def _distribution(values):
    data = sorted(x for x in values if x is not None)

    def percentile(p):
        return data[(len(data) * p - 1) // 100] if data else None

    return {"n": len(data), "p50": percentile(50), "p95": percentile(95)}


def _result(record):
    status = (record.get("independent") or {}).get("status")
    return status if status in {"passed", "failed"} else None


def summarize(trials):
    """Count a started trial even if no candidate ever reached the grader."""
    rounds = [r for t in trials for r in t["rounds"]]
    attempts = [r for r in rounds if r["proposal_status"] is not None]
    scores = [r["independent"] for r in rounds if r.get("independent")]

    def total(key):
        values = [r[key] for r in attempts]
        return sum(values) if values and None not in values else None

    pairs = []
    for trial in trials:
        if not trial["started"]:
            continue
        first = trial["rounds"][0]
        last = trial["rounds"][-1]
        # A missing or unconfirmed second candidate cannot inherit a prior pass.
        final = _result(last) if trial["status"] in {"passed", "exhausted"} else None
        pairs.append((_result(first), final))
    durations = {k: _distribution(r[k] for r in attempts) for k in _TIMES}
    durations["task_ms"] = _distribution(t["elapsed_ms"] for t in trials)
    durations["oracle_ms"] = _distribution(r.get("duration_ms") for r in scores)
    return {
        "planned": len(trials), "started": len(pairs), "unstarted": len(trials) - len(pairs),
        "statuses": dict(Counter(t["status"] for t in trials)),
        "reasons": dict(Counter(t["reason"] for t in trials if t["reason"])),
        "first_passed": sum(a == "passed" for a, b in pairs),
        "final_passed": sum(b == "passed" for a, b in pairs),
        "improved": pairs.count(("failed", "passed")), "regressed": pairs.count(("passed", "failed")),
        "unpaired": sum(None in pair for pair in pairs),
        "repairs": sum(r["round"] == 2 for r in attempts),
        "development_misses": sum(r["test_status"] == "passed" and
                                  (r.get("independent") or {}).get("status") == "failed" for r in rounds),
        "reservations": len(attempts), "responses": sum(r["response_received"] is True for r in attempts),
        "valid_proposals": sum(r["proposal_status"] == "accepted" for r in attempts),
        "oracle_planned": sum(bool(r["source_sha256"]) for r in rounds),
        "oracle_runs": sum("run_id" in s for s in scores),
        "oracle_errors": sum(s["status"] not in {"passed", "failed"} for s in scores),
        "oracle_reasons": dict(Counter(s["reason"] for s in scores)),
        "oracle_statuses": dict(Counter(s["status"] for s in scores)),
        "billed_cost": None, "durations_ms": durations,
        **{k: total(k) for k in _USAGE}, **{k: sum(r[k] for r in rounds) for k in _CALLS},
    }


def _controls_ok(trials):
    """Known outcomes of the *scripted* public controls, never a model quality gate."""
    identities = set()
    for trial in trials:
        case = TASKS[trial["task"]]
        count = 1 if case.slug in {"pagination", "labels"} else 2
        expected = "exhausted" if case.slug == "timezone" else "passed"
        if (not trial["started"] or trial["status"] != expected or len(trial["rounds"]) != count
                or not trial["base_commit"]):
            return False
        for r in trial["rounds"]:
            second = r["round"] == 2
            score = r.get("independent") or {}
            outcome = expected if r["round"] == count else "repairable"
            correct = case.slug == "pagination" or second and case.slug != "timezone"
            if (score.get("status") != ("passed" if correct else "failed")
                    or r["outcome"] != outcome
                    or r["test_status"] != ("passed" if outcome == "passed" else "failed")
                    or bool(r["feedback_codes"]) != (outcome != "passed")
                    or r["proposal_status"] != "accepted" or r["provider_attempts"] != 1
                    or r["live_attempts"] != 0 or not r["response_received"]
                    or r["edit_calls"] != 1 or r["test_calls"] != 1 or r["unauthorized_dispatches"]
                    or not r["source_sha256"] or not r["snapshot_digest"] or not r["evidence_digest"]):
                return False
            for key in (r["task_id"], r["edit_receipt"], r["test_receipt"], score.get("run_id")):
                if not key or key in identities:
                    return False
                identities.add(key)
    return True


def _frozen(trials):
    clean = deepcopy(trials)
    for item in clean:
        for row in item["rounds"]:
            row.pop("independent", None)
    return _digest(clean)


_BOUND = {"version", "scope", "context", "trials", "freeze_sha256", "total_ms", "status"}
_OFFLINE = {"provider": "simulated", "approvals": "authenticated_fixture",
            "real_inference": "not_run", "external_delivery": "not_run", "holdout_model_attempts": 0}


def _results_digest(report):
    return _digest({k: report[k] for k in _BOUND})


def replay(report):
    """Recalculate all denominators and reject incomplete or inconsistent evidence."""
    _require(type(report) is dict and set(report) == _BOUND | {"results_sha256", "summary"}
             and _count(report["total_ms"]) and type(report["version"]) is int)
    identity = dict(report["context"])
    for key, value in _OFFLINE.items():
        _require(canonical_json(identity.pop(key)) == canonical_json(value))
    backend = DockerTestBackend(identity.pop("test_image_id"))
    _require(identity.pop("backend_digest") == backend.digest)
    _identity(identity)
    trials = report["trials"]
    _require(report["version"] == 1 and report["scope"] == "offline_development_controls"
             and [t["task"] for t in trials] == list(TASKS)
             and report["status"] in {"passed", "failed", "interrupted"}
             and report["freeze_sha256"] == _frozen(trials)
             and report["results_sha256"] == _results_digest(report))
    for t in trials:
        task = TASKS[t["task"]]
        row = deepcopy(t)
        row.pop("task")
        elapsed = row.pop("elapsed_ms")
        _require(elapsed is None or _count(elapsed))
        for r in row["rounds"]:
            score = r.pop("independent", None)
            _check_score(task, r, score, report["context"]["backend_digest"])
            if report["status"] != "interrupted":
                _require(bool(r["source_sha256"]) == bool(score))
        _validate_trial(task, row)
    expected = summarize(trials)
    _require(canonical_json(expected) == canonical_json(report["summary"]))
    if report["status"] != "interrupted":
        _require((report["status"] == "passed") == _controls_ok(trials))
    return expected


def _publish(path, data, *, first=False):
    """Create exclusively, then atomically replace only this run's checkpoint."""
    raw = (json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with tmp:
            tmp.write(raw)
            tmp.flush()
            os.fsync(tmp.fileno())
        if first:
            os.link(tmp.name, path)
        else:
            os.replace(tmp.name, path)
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def _elapsed(start):
    return (monotonic_ns() - start) // 1_000_000


def _identity(context):
    _require(set(context) == {"model_image_id", "commit", "dirty", "manifest_sha256"}
             and _hex(context["commit"], 40) and type(context["dirty"]) is bool
             and _hex(context["manifest_sha256"])
             and re.fullmatch("sha256:[a-f0-9]{64}", context["model_image_id"]))


def collect(path, context, backend: DockerTestBackend, trial, *, grader=grade, preflight=None):
    """Run the fixed plan once. Holdout paths and arbitrary task selection are not inputs."""
    _identity(context)
    _require(isinstance(backend, DockerTestBackend))
    path = Path(path).absolute()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    trials = [{"task": slug, "elapsed_ms": None, "status": "not_started", "reason": None,
               "base_commit": None, "started": False, "rounds": []} for slug in TASKS]
    report = {
        "version": 1, "scope": "offline_development_controls", "status": "planned",
        "context": {**context, "test_image_id": backend.image_id, "backend_digest": backend.digest,
                    **_OFFLINE},
        "trials": trials, "freeze_sha256": None,
    }
    _publish(path, report, first=True)
    start = monotonic_ns()

    def finish(status):
        report.update(status=status, total_ms=_elapsed(start),
                      freeze_sha256=report["freeze_sha256"] or _frozen(trials), summary=summarize(trials))
        report["results_sha256"] = _results_digest(report)
        replay(report)
        _publish(path, report)
        return report

    with tempfile.TemporaryDirectory(prefix="aetheros-eval-") as private:
        try:
            try:
                ready = preflight is None or preflight()
            except Exception:
                ready = False
            if not ready:
                for row in trials:
                    row.update(status="blocked", reason="preflight_failed")
                return finish("failed")

            report["status"] = "collecting"
            for idx, case in enumerate(TASKS.values()):
                root = Path(private) / case.slug
                root.mkdir(mode=0o700)
                began = monotonic_ns()
                writing = False

                def checkpoint(event):
                    nonlocal writing
                    _validate_trial(case, event)
                    _advance(trials[idx], event)
                    trials[idx] = dict(deepcopy(event), task=case.slug, elapsed_ms=_elapsed(began))
                    writing = True
                    _publish(path, report)
                    writing = False

                try:
                    last = trial(root, case, checkpoint=checkpoint)
                    _require(last["status"] in _FINAL)
                    checkpoint(last)
                except Exception:
                    if writing:
                        raise
                    row = trials[idx]
                    row.update(status="unknown" if row["started"] else "blocked",
                               reason="unconfirmed" if row["started"] else "bad_record",
                               elapsed_ms=_elapsed(began))
                    _publish(path, report)

            # No additional proposal, approval or repair can happen after this point.
            report.update(status="grading", freeze_sha256=_frozen(trials))
            _publish(path, report)
            for row in trials:
                case = TASKS[row["task"]]
                for record in row["rounds"]:
                    if record["source_sha256"]:
                        record["independent"] = _score(Path(private) / case.slug, case, record, backend, grader)
                        _publish(path, report)
            return finish("passed" if _controls_ok(trials) else "failed")
        except KeyboardInterrupt:
            for row in trials:
                if row["status"] == "running":
                    row.update(status="unknown" if row["started"] else "blocked", reason="interrupted")
            finish("interrupted")
            raise
