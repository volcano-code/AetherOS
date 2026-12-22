"""New development probe on the public H1 excerpt. Never extends either R4-06 ledger."""
import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import entry_guard, pair_agent, pair_batch, pair_followup, pair_judge
from aetheros.history import pair_protocol, receipt_v2
from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint
from aetheros.history.pilot_batch import save
from aetheros.history.snapshot import digest
from aetheros.ledger.models import canonical_json

ROOT = pair_protocol.ROOT / "docs/evidence/r4-06"
SLOT = dict(case="H1", arm="development", id="guard-H1")
CAP = 96


def prepare(repo):
    pair_protocol.check(pair_followup.PARENT, pair_followup.PARENT_SHA)
    frozen = pair_protocol.load_checked(ROOT / "frozen.json", pair_followup.PRIMARY)
    original = frozen["results"][0]["partial"]
    turn = pair_protocol.load_checked(ROOT / "partial/fixed.json", original["fixed.json"])
    task = pair_agent.view("H1", repo)
    choice, _, _ = pair_agent._locate(task, "A", turn)
    require(choice["status"] == "selected" and "edit.started" in original, "unexpected historical excerpt")
    citation = choice["citation"]
    goal = canonical_json(dict(issue=task.issue, symbol=citation["symbol"],
                               code=pair_agent.excerpt(task, citation), reply=dict(guard=None)))
    return task.files[task.target], citation, goal


def recover(source, citation, goal, turn):
    receipt_v2.check_turn(turn, goal, output_tokens=CAP)
    guard = pair_batch.parse_protocol_json(turn["response"].encode())["guard"]
    reason, candidate, patch = "stopped", None, None
    if guard.strip():
        try:
            candidate, patch = entry_guard.render(source, citation, guard)
        except ValueError:
            reason = "invalid"
        else:
            reason = "proposed"
    info = dict(development_only=True, citation=citation, status=reason, turn=turn,
                policy=receipt_v2.policy(output_tokens=CAP),
                system_sha256=digest(entry_guard.SYSTEM.encode()),
                source_sha256=digest(Path(entry_guard.__file__).read_bytes()),
                candidate_sha256=digest(candidate) if candidate else None,
                patch_sha256=digest(patch) if patch else None)
    return info, patch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("probe", "judge", "replay"))
    parser.add_argument("--repos", required=True, type=Path)
    parser.add_argument("--dir", type=Path, required=True)
    parser.add_argument("--sha256")
    parser.add_argument("--report-sha256")
    args = parser.parse_args()
    source, cite, goal = prepare(args.repos)
    folder = args.dir
    artifact = folder / "proposal.json"
    if args.mode == "probe":
        folder.mkdir(mode=0o700)
        save(folder / "started.json", dict(goal_sha256=digest(goal.encode()), previous=pair_followup.PRIMARY))
        turn = asyncio.run(receipt_v2.generate(goal, system=entry_guard.SYSTEM, output_tokens=CAP))
        info, _ = recover(source, cite, goal, turn)
        save(artifact, info)
        return dict(status=info["status"], sha256=digest(artifact.read_bytes()))
    saved = pair_protocol.load_checked(artifact, args.sha256)
    info, patch = recover(source, cite, goal, saved["turn"])
    require(fingerprint(saved) == fingerprint(info), "different candidate")
    row = dict(slot=SLOT, proposal=info)
    grant = pair_batch.approval(row, args.sha256) if patch else None
    report = folder / "report.json"
    if args.mode == "judge":
        protocol, admission = pair_protocol.inputs()
        require(not report.exists(), "already graded")
        save(folder / "judge.started", grant)
        receipt = (pair_judge.grade(key="H1", repo=args.repos, patch=patch,
                                   candidate_sha256=info["candidate_sha256"], protocol=protocol,
                                   admission=admission) if patch else None)
        save(report, dict(proposal_sha256=args.sha256, approval=grant, receipt=receipt))
        return dict(status=receipt["status"] if receipt else info["status"], sha256=digest(report.read_bytes()))
    data = pair_protocol.load_checked(report, args.report_sha256)
    require(data["proposal_sha256"] == args.sha256 and data["approval"] == grant, "wrong approval")
    if not patch:
        require(data["receipt"] is None, "unauthorized run")
        return dict(status=info["status"])
    result = pair_batch._check_grade(data["receipt"], row, *pair_protocol.inputs(), set())
    require(result == data["receipt"]["status"], "wrong status")
    return dict(status=result, usage=info["turn"]["metrics"]["usage"])


if __name__ == "__main__":
    print(json.dumps(main(), indent=2, allow_nan=False))
