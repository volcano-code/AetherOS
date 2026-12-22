"""One synthetic length probe. Never uses evaluation prompts, tests, credentials or external services."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import admit_runner, edit_turn, function_search, patch_v3, receipt_v2, repair_v2
from aetheros.history.admission import require
from aetheros.history.admit_catalog import PYTEST_IMAGE
from aetheros.history.pair_protocol import load_checked
from aetheros.history.pilot_batch import save
from aetheros.history.snapshot import digest

LABELS = "draft picked reading opened parsed located planned editing rejected revised applied building testing passed failed approved released archived".split()
SOURCE = b"def label(code):\n    return 'unknown'\n"
TARGET = "src/phase_label.py"
DRIVER = b"from phase_label import label\nobservations = [label(i) for i in [-1,*range(18),18,99]]\n"
EXPECTED = ["unknown", *LABELS, "unknown", "unknown"]


def request():
    names = ", ".join(f"{n}={s}" for n, s in enumerate(LABELS))
    issue = ("Return the given lower-case string for each integer code. Keep 'unknown' otherwise. "
             "For line coverage use exactly 18 separate two-line if statements with indented return "
             "on the next line, then a final default return. No mapping or one-line conditions. " + names)
    cite, = function_search.search({TARGET: SOURCE}, digest(SOURCE), "label code")
    evidence = dict(rank="1", path=TARGET, symbol="label",
                    code=patch_v3.numbered(cite, SOURCE.decode().rstrip()))
    prompt = repair_v2._ask("edit", patch_v3.SYSTEM, issue=issue, evidence=evidence,
                            diagnosis="Line 2 returns unknown even for valid codes.", reply=patch_v3.REPLY)
    return cite, prompt


def render(event, cite, prompt):
    if "error" in event:
        return dict(status=event["error"]["category"]), None
    turn = event["turn"]
    edit_turn.check_turn(turn, prompt["goal"])
    try:
        module, patch = patch_v3.render(SOURCE, cite, turn["response"])
    except ValueError as exc:
        return dict(status=str(exc)), None
    return dict(status="proposed", candidate_sha256=digest(module), patch_sha256=digest(patch),
                added_lines=len(module.splitlines())-1), module


def test(module):
    files = {**admit_runner.envelope(()), TARGET: module, "independent.py": DRIVER}
    values, receipt = admit_runner.execute(PYTEST_IMAGE, files, TARGET)
    return dict(receipt, **admit_runner.grade_independent(values, EXPECTED))


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("mode", choices=("generate", "judge", "verify"))
    cli.add_argument("--dir", required=True, type=Path)
    cli.add_argument("--proposal-sha256")
    cli.add_argument("--report-sha256")
    args = cli.parse_args()
    cite, prompt = request()
    proposal = args.dir / "proposal.json"
    report = args.dir / "report.json"
    policy = dict(synthetic=True, affects_score=False, prompt_sha256=admit_runner.fingerprint(prompt),
                  program_sha256=digest(Path(__file__).read_bytes()), budget=edit_turn.BUDGET.descriptor())
    if args.mode == "generate":
        args.dir.mkdir(mode=0o700)
        save(args.dir / "started.json", policy)
        try:
            event = dict(turn=asyncio.run(edit_turn.generate(prompt["goal"], system=prompt["system"])))
        except receipt_v2.ReceiptError as exc:
            event = dict(error=repair_v2._problem(exc))
        decision, _ = render(event, cite, prompt)
        save(proposal, dict(policy=policy, event=event, decision=decision))
        return dict(proposal_sha256=digest(proposal.read_bytes()), decision=decision)
    record = load_checked(proposal, args.proposal_sha256)
    decision, module = render(record["event"], cite, prompt)
    require(record["policy"] == policy and record["decision"] == decision, "changed probe")
    if args.mode == "judge":
        save(args.dir / "judging.json", dict(proposal_sha256=args.proposal_sha256))
        evidence = dict(synthetic=True, proposal_sha256=args.proposal_sha256, parent=test(SOURCE),
                        after=test(module) if module else None)
        save(report, evidence)
        return dict(report_sha256=digest(report.read_bytes()), **evidence)
    evidence = load_checked(report, args.report_sha256)
    require(evidence["proposal_sha256"] == args.proposal_sha256 and evidence["synthetic"] is True,
            "wrong probe receipt")
    for key, blob in (("parent", SOURCE), ("after", module)):
        if blob is None:
            require(evidence[key] is None, "unexpected test")
            continue
        actual = test(blob)
        require(all(evidence[key][k] == actual[k] for k in ("matched", "total", "observed_sha256")),
                "observation changed")
    return dict(verified=True, decision=decision)


if __name__ == "__main__":
    print(json.dumps(main(), indent=2))
