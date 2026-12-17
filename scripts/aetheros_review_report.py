"""Check the public walkthrough records and derive the matched before/after counts."""

import ast
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aetheros.evaluation.agent_cases import PUBLIC
from aetheros.workbench.patch import digest, patch_text
from aetheros.workbench.queue import _issue
from scripts.aetheros_pairs import read_batch, replay

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "evals/review/v1.json"
EVIDENCE = ROOT / "docs/evidence/r3-09"
BASE = "9f91e119fd75469d0217df13e149e26dcee560f8"
CHANGE = "5148674cc8f3609325b95a1d6a227b34cfe93e3a"


def check(ok):
    if not ok:
        raise ValueError("inconsistent walkthrough evidence")


def read(folder, names):
    path = EVIDENCE / folder
    data = json.loads((path / "result.json").read_bytes())
    check(data["kind"] == "browser_self_check" and data["human"] == {
        "participants": 0, "misclicks": None, "help_requests": None,
        "wait_ms": None, "completion_ms": None,
    })
    check(set(data["screenshots"]) == set(names))
    for name in names:
        check(sha256((path / (name + ".png")).read_bytes()).hexdigest() == data["screenshots"][name])
    return data


def historical():
    policy, batch = read_batch()
    _, report = replay(policy, batch)
    equal = cosmetic = failed = 0
    for (task, _, _, source), slot in zip(batch, report["slots"], strict=True):
        if source is not None and ast.dump(ast.parse(source)) == ast.dump(ast.parse(task.before)):
            equal += int(source == task.before)
            cosmetic += int(source != task.before)
            failed += int(not slot["passed"])
    return dict(slots=len(batch), identical_bytes=equal, changed_text_same_ast=cosmetic,
                same_ast_failed=failed)


def counts(cases, report):
    check(report["mode"] == "controls" and report["provider"] == "scripted_fixture"
          and report["model_calls"] == 0 and report["cases_sha256"] == sha256(FIXTURES.read_bytes()).hexdigest())
    hits = false_alarms = positives = 0
    for i, (case, row) in enumerate(zip(cases, report["rows"], strict=True)):
        task = PUBLIC[_issue(case["issue"])["case_id"]]
        original, candidate = task.before, case["candidate"]
        check(original != candidate and case["same"] is (
            ast.dump(ast.parse(original)) == ast.dump(ast.parse(candidate))))
        check(row["id"] == case["id"] and row["issue"] == case["issue"]
              and row["width"] == (390 if i % 4 in (1, 2) else 1440)
              and row["before"] == digest(original) and row["after"] == digest(candidate)
              and row["diff_sha256"] == digest(patch_text(original, candidate)))
        check(type(row["warning"]) is bool and row["status"] == "denied"
              and row["receipts"] == 1 and row["dispatches"] == 0)
        check(0 <= row["to_review_ms"] <= row["elapsed_ms"] and row["proposal_ms"] >= 0
              and row["decision_wait_ms"] >= 0)
        positives += case["same"]
        hits += case["same"] and row["warning"]
        false_alarms += not case["same"] and row["warning"]
    check(len(cases) == 8 and positives == 4)
    return dict(warned=hits, positives=positives, false_alarms=false_alarms, negatives=len(cases)-positives,
                denials=len(cases), dispatches=sum(r["dispatches"] for r in report["rows"]))


def delivery(data):
    check(data["mode"] == "delivery" and data["issue"] == 13 and data["state"] == "published"
          and data["verdict"] == "scripted_accept" and data["delivery"] == "local_git_fixture"
          and data["receipts"] == data["dispatches"] == 3)
    checks = data["checks"]
    check(checks["clean_index"] is True and re.fullmatch("[0-9a-f]{64}", data["patch_sha256"]))
    for suite, size in (("development", 3), ("independent", 5)):
        grade = checks[suite]
        check(grade["status"] == "passed" and grade["matched"] == grade["total"] == size)
    t = data["script_ms"]
    check(0 < t["to_review"] <= t["to_download"] < t["to_feedback_and_trace"] and t["verify"] > 0)
    ledger = data["ledger"]
    usage = ledger["usage"]
    check(ledger["metered_calls"] == ledger["model_calls"] > 0
          and usage["prompt_tokens"] + usage["completion_tokens"] == usage["total_tokens"])
    return dict(wall_ms=t["to_feedback_and_trace"], calls=ledger["model_calls"],
                tokens=usage["total_tokens"], clean_checks=8)


def summarize():
    cases = json.loads(FIXTURES.read_bytes())
    shots = ("fallback_parentheses", "cursor_step", "csv_comment", "denied")
    before, after = [read(k, shots) for k in ("before", "after")]
    check(before["commit"] == BASE and after["commit"] == CHANGE and before["browser"] == after["browser"])
    a, b = counts(cases, before), counts(cases, after)
    first, repeated = [read(k, ("edit", "accepted")) for k in ("delivery", "recheck")]
    check(first["commit"] == "7f77b583bde94dbc85dc3921a456dc971ff107ca" and repeated["commit"] == CHANGE)
    check(first["patch_sha256"] == repeated["patch_sha256"]
          and first["checks"]["source_sha256"] == repeated["checks"]["source_sha256"])
    return dict(kind="browser_self_check", participants=0, historical=historical(), before=a, after=b,
                recommendation="keep" if b["warned"] > a["warned"] and not b["false_alarms"] else "revert",
                delivery=delivery(first), recheck=delivery(repeated), same_patch=True)


if __name__ == "__main__":
    print(json.dumps(summarize(), indent=2, sort_keys=True))
