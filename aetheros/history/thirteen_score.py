"""Audit prompt/receipt chains and grade only public winners after sealing."""
from collections import Counter
import re
from statistics import median

from . import thirteen as run
from .admission import require
from .admit_runner import fingerprint
from .thirteen_cases import CASES
from .thirteen_oracle import observe


def same(a, b, message):
    require(fingerprint(a) == fingerprint(b), message)


def audit_history(item, history, execute=False):
    """Rebuild every prompt including second-turn feedback, never ask the model again."""
    require(1 <= len(history) <= 2, "budget")
    prior, seen, code = None, set(), None
    for n, attempt in enumerate(history):
        require(not n or prior, "continued after success")
        expected, code = run.candidate(item, item.prompt(prior), attempt["turn"], seen)
        if code is not None:
            rows = item.run(code) if execute else attempt["public"]
            run.compare(item, expected, rows)
        same(attempt, expected, "invalid public attempt")
        prior = run.feedback(expected)
    require(not prior or len(history) == 2, "missing attempt")
    return code if not prior else None


def check(data, frozen):
    run.validate(data)
    session = frozen["session"]
    require(session["arm"] == run.ARM and session["removed"] is True and session["exited"] is True
            and re.fullmatch("[a-f0-9]{64}", session["session_sha256"]), "invalid inference session")
    require(frozen["plan"] == fingerprint(data) and list(frozen["results"]) == list(CASES), "wrong batch")
    for key, history in frozen["results"].items():
        require(1 <= len(history) <= 2, "budget")
        entry = data["controls"][key]
        seen = set()
        for n, a in enumerate(history):
            turn = a["turn"]
            require(fingerprint({k: v for k, v in turn.items() if k != "sha256"}) == turn["sha256"], "turn changed")
            require(turn["version"] == session["version"] and turn["model"] == run.eleven_model.PROFILES[run.ARM][1],
                    "different model")
            if "module" in a:
                require(a["module"] not in seen and re.fullmatch("[0-9a-f]{64}", a["module"]),
                        "not a fresh candidate")
                seen.add(a["module"])
                checks = [entry["after"][i] for i in entry["public"]]
                require(len(a["public"]) == len(checks), "incomplete public observations")
                same(a["error"], None if fingerprint(checks) == fingerprint(a["public"]) else "wrong_result",
                     "public score changed")
            else:
                require(a["error"] and "public" not in a, "invalid edit credited")
            require(bool(a["error"]) or n == len(history)-1, "continued after success")
        require(len(history) == 2 or not history[-1]["error"], "incomplete run")


def grade(roots, data, frozen, repeat_public=False):
    check(data, frozen)
    # Audit every slot before running the first held-out test.
    winners = {}
    for task in run.tasks():
        key = task["id"]
        item = run.problem(roots, task, data["controls"][key])
        code = audit_history(item, frozen["results"][key], repeat_public)
        if code is not None:
            winners[key] = code
    tests = {}
    for key, code in winners.items():
        case = CASES[key]
        indices = data["controls"][key]["hidden"]
        tests[key] = observe(code, case.driver, [case.rows[i] for i in indices])
    return dict(frozen=fingerprint(frozen), tests=tests)


def report(data, frozen, grades):
    check(data, frozen)
    results = frozen["results"]
    expected = {k for k, h in results.items() if h[-1]["error"] is None}
    require(grades["frozen"] == fingerprint(frozen) and grades["tests"].keys() == expected,
            "missing or extra grades")
    totals, outcomes, repositories, reasons = Counter(), {}, {}, Counter()
    elapsed = []
    for task in run.tasks():
        key = task["id"]
        entry, history = data["controls"][key], results[key]
        repo = repositories.setdefault(task["repo"], dict(tasks=0, passed=0))
        repo["tasks"] += 1
        for a in history:
            totals["calls"] += 1
            totals["executable"] += int("module" in a)
            reasons[a["error"] or "public_pass"] += 1
            totals.update(a["turn"]["usage"])
            elapsed.append(a["turn"]["elapsed_ms"])
        totals["tasks"] += 1
        totals["valid_first"] += int("module" in history[0])
        totals["any_valid"] += int(any("module" in a for a in history))
        totals["public_pass"] += int(key in expected)
        totals["corrective_calls"] += int(len(history) == 2)
        totals["after_execution"] += int(history[0]["error"] == "wrong_result")
        remaining = None
        if key in expected:
            checks = [entry["after"][i] for i in entry["hidden"]]
            observed = grades["tests"][key]
            remaining = sum(fingerprint(x) != fingerprint(y) for x, y in zip(checks, observed, strict=True))
        passed = remaining == 0
        repo["passed"] += int(passed)
        totals["passed"] += int(passed)
        totals["first_pass"] += int(passed and len(history) == 1)
        totals["recovered_execution"] += int(passed and history[0]["error"] == "wrong_result")
        totals["recovered_invalid"] += int(passed and len(history) == 2 and history[0]["error"] != "wrong_result")
        outcomes[key] = dict(symbol=task["symbol"], rounds=[a["error"] or "public_pass" for a in history],
                             hidden_rows=len(entry["hidden"]), hidden_failed=remaining, passed=passed,
                             tokens=sum(a["turn"]["usage"]["total_tokens"] for a in history),
                             latency_ms=sum(a["turn"]["elapsed_ms"] for a in history))
    return dict(scope="given_function", totals=dict(totals), repositories=repositories, reasons=dict(reasons),
                inference_ms=dict(total=sum(elapsed), median_call=median(elapsed), max_call=max(elapsed)),
                outcomes=outcomes)
