"""Rebuild file choices and identify failed stages from public traces and pinned parents.

Read-only diagnostics, separate from the registered scoring rules. No inference or sandbox runs.
"""

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import followup_grade, pair_agent, pair_batch, pair_followup
from aetheros.history import pair_protocol, pair_score
from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint
from aetheros.history.snapshot import digest
from aetheros.integrations.hermes.workspace_client import parse_protocol_json

ROOT = pair_protocol.ROOT / "docs/evidence/r4-06"


def interrupted_read(task, read):
    """Recreate the prompt for the last dispatch, never a missing answer."""
    refs = task.index()
    matches, inspected = [], []

    def dispatch(name, args):
        result = pair_agent.locator.invoke(refs.index, name, args)
        dest = matches if name == "search" else inspected
        dest.extend(refs.source(hit)[0] for hit in result["citations"])
        return result, {}

    plan = pair_agent.locator._plan(refs, task.issue, dispatch)
    goal, _ = next(plan)
    for i in (1, 2, 3):
        prefix = f"autonomous/turn-{i}"
        require(read(prefix + ".started") == digest(goal.encode()).encode(), "wrong interrupted prompt")
        if i < 3:
            goal, _ = plan.send(parse_protocol_json(read(prefix + ".json")))
    plan.close()
    only, = inspected
    return dict(status=None, matches=matches, inspected=only)


def inspect_partial(root, task, record):
    """The first incomplete generation is not credited as located in the frozen score."""
    identifiers = record["partial"]

    def read(name):
        path = root / name
        raw = path.read_bytes()
        require(digest(raw) == identifiers[name], "unknown turn differs")
        return raw

    arm = record["slot"]["arm"]
    saved = "fixed.json" if arm == "A" else "autonomous/report.json"
    if saved not in identifiers:
        if arm == "B" and "autonomous/turn-3.started" in identifiers:
            require("autonomous/turn-3.json" not in identifiers and "edit.started" not in identifiers,
                    "unexpected answer after interrupted read")
            return interrupted_read(task, read)
        return None
    turn = parse_protocol_json(read(saved))
    if arm == "A":
        require(read("fixed.started") == turn["prompt_sha256"].encode(), "wrong search")
    else:
        for i, step in enumerate(turn["steps"], 1):
            prefix = f"autonomous/turn-{i}"
            require(parse_protocol_json(read(prefix + ".json")) == step["turn"]
                    and read(prefix + ".started") == step["turn"]["prompt_sha256"].encode(),
                    "changed partial locator")
    choice, _, used = pair_agent._locate(task, arm, turn)
    if "edit.started" in identifiers:
        require(choice["status"] == "selected", "unjustified edit attempt")
        goal, _ = pair_agent.editor_goal(task, choice["citation"], used)
        require(read("edit.started") == digest(goal.encode()).encode(), "wrong editor prompt")
    return choice


def diagnose(root, repo, row, outcome, *, supplement=False):
    slot = row["slot"]
    status = outcome["status"]
    if row.get("status") == "missing":
        return dict(slot=slot["id"], status=status, stage="not_started")
    task = pair_agent.view(slot["case"], repo)
    trace = row.get("trace", {})
    prop = row.get("proposal", {})
    reason = None
    if row.get("status") == "unknown":
        folder = root / "partial"
        if supplement:
            folder /= slot["id"]
        choice = inspect_partial(folder, task, row)
        stage = "editor_interrupted" if "edit.started" in row["partial"] else "locator_interrupted"
    else:
        choice = prop["location"]
        if status == "unknown":
            stage = "testing_interrupted"
        elif status == "invalid" and not prop["located"]:
            stage, reason = "locator_rejected", choice["reason"]
        elif status == "invalid" and prop["status"] == "invalid":
            stage = "editor_rejected"
            try:
                pair_agent.pair_edit.render(task.files[task.target], choice["citation"],
                                            trace["editor"]["response"])
            except ValueError as exc:
                reason = str(exc)
            else:
                raise ValueError("accepted edit labelled invalid")
        elif status == "invalid":
            stage = "apply_rejected"
        elif status == "stopped":
            stage = "editor_stopped" if prop["located"] else "locator_stopped"
        else:
            stage = status
    info = dict(slot=slot["id"], status=status, stage=stage, reason=reason,
                target=task.target, selection=choice["status"] if choice else None)
    if choice and "matches" in choice:
        if choice.get("inspected"):
            info["inspected"] = choice["inspected"]
        candidates = choice["matches"]
        info.update(eligible_ranks=[i for i, c in enumerate(candidates, 1) if c["path"] == task.target],
                    candidates=[c["path"] + "::" + c["symbol"] for c in candidates],
                    selected=choice.get("citation"))
    return info


def review(repo, root, index, *, supplement=False):
    inventory = (root / "SHA256SUMS").read_bytes()
    require(digest(inventory) == index, "unapproved result set")
    hashes = {line.split()[1]: line.split()[0] for line in inventory.decode().splitlines()}
    verified = {k: pair_protocol.load_checked(root / k, hashes[k]) for k in
                ("protocol.json", "frozen.json", "report.json")}
    frozen, approved = verified["frozen.json"], hashes["frozen.json"]
    report, policy = verified["report.json"], verified["protocol.json"]
    if supplement:
        require(fingerprint(policy) == fingerprint(pair_followup.protocol()), "wrong protocol")
        pair_followup.reconstruct(repo, frozen)
        grades = report["grades"]
        expected = dict(batch_sha256=approved, grades=grades,
                        **followup_grade.score(frozen, approved, grades))
        require(fingerprint(expected) == fingerprint(report), "changed follow-up")
    else:
        require(fingerprint(policy) == fingerprint(pair_protocol.protocol()), "wrong protocol")
        pair_batch.replay(repo, frozen, approved, policy, False, report)
    details = [diagnose(root, repo, r, o, supplement=supplement) for r, o in
               zip(frozen["results"], report["rows"], strict=True)]
    require([r["slot"] for r in details] == [s["id"] for s in pair_score.schedule()],
            "incomplete diagnostics")
    return dict(index_sha256=index, stages=dict(Counter(r["stage"] for r in details)), slots=details)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repos", type=Path, required=True)
    parser.add_argument("--primary-index", required=True)
    parser.add_argument("--supplement-index", required=True)
    args = parser.parse_args()
    output = dict(primary=review(args.repos, ROOT, args.primary_index),
                  supplement=review(args.repos, ROOT / "supplement", args.supplement_index, supplement=True))
    print(json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False))
