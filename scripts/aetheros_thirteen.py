"""Recount pinned artifacts; optionally rebuild from local Git objects and run isolated checks."""
import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import thirteen as run, thirteen_score as score
from aetheros.history.admission import require, save_new
from aetheros.history.snapshot import digest

PINS = {
    "plan": "7d7503c95ad318282930321585fe0294d0b7e6faaede571d8e5222bd6786b05d",
    "frozen": "cf0ab529b73f25ea21bf92ca64af200ef83e13806c20c3084306944d2c1d3b25",
    "grades": "00d80efdc21e90e5dff96b45d8704d292c0479cd6901adb2767d0e3c650746b9",
    "report": "32c92f6b6cf034d33df694d88c907737155c415a7f5319c973ab4e8644ce1cd6"
}


def read(directory, name, pinned=False):
    raw = (directory/(name+".json")).read_bytes()
    if pinned:
        require(digest(raw) == PINS[name], name+" differs from release")
    return json.loads(raw)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["recount", "verify", "repeat", "grade"])
    parser.add_argument("--repos", nargs=3, type=Path, metavar=("COMFY", "CLAW", "SKILLS"))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--seal", help="SHA256 of your repeat's frozen.json, required for grade")
    args = parser.parse_args()
    if args.action != "recount" and not args.repos:
        parser.error("supply --repos for local Git objects")
    names = ["ComfyUI", "AutoResearchClaw", "academic-research-skills"]
    roots = dict(zip(names, args.repos or []))
    pinned = args.action in ("recount", "verify")
    if pinned and args.output:
        parser.error("recount and verify use published evidence only")
    if not pinned and not args.output:
        parser.error("use --output for a separate repeat")
    directory = run.EVIDENCE if pinned else args.output
    data = read(run.EVIDENCE, "plan", True)
    if args.action in ("verify", "repeat"):
        score.same(run.plan(roots), data, "historical controls changed")
    if args.action == "repeat":
        directory.mkdir()
        result = asyncio.run(run.batch(roots, data, directory/"ledger"))
        save_new(directory/"frozen.json", result)
        print("seal", digest((directory/"frozen.json").read_bytes()))
        return
    if not pinned:
        require(directory.resolve() != run.EVIDENCE and args.seal and
                digest((directory/"frozen.json").read_bytes()) == args.seal, "unapproved seal")
    frozen = read(directory, "frozen", pinned)
    if pinned:
        grades = read(directory, "grades", True)
        if args.action == "verify":
            score.same(score.grade(roots, data, frozen, repeat_public=True), grades, "grades changed")
    else:
        grades = score.grade(roots, data, frozen)
        save_new(directory/"grades.json", grades)
    report = score.report(data, frozen, grades)
    if pinned:
        score.same(report, read(directory, "report", True), "report changed")
    else:
        save_new(directory/"report.json", report)
    print(json.dumps({k: v for k, v in report.items() if k != "outcomes"}, indent=2))


if __name__ == "__main__":
    main()
