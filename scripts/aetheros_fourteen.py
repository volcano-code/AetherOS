"""R4-14 offline validation, paired reproduction and local Coder profile registration."""

import argparse
import asyncio
from difflib import unified_diff
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import fourteen as run, fourteen_score as score
from aetheros.history.admission import require, save_new
from aetheros.history.snapshot import digest

PINS = {
    "plan": "df3dff84811b9ebab3c0f2893b7d0a8f75e543fad9d2402704eaf9b89142d552",
    "frozen": "a070ed91dcfd0e879621fce0de7f3167d8fe1a766be897fce7bb786ffd283223",
    "ablation": "c2884163ffb001ea1d7ee11838aa6ba41b2ac621b3cbac7045adb9877dd90316",
    "grades": "37c0246f2ac1785cf7836ab260df76bb61ab82243c1f8f56e1d170ef61feade7",
    "report": "2b8633cd35b6504d4517fec1bd5e30a3e9ba8321a76d2daf4ba70acf172bf1ba",
}
NAMES = ["ComfyUI", "AutoResearchClaw", "academic-research-skills"]


def load(directory, name):
    raw = (directory / (name + ".json")).read_bytes()
    if directory.resolve() == run.EV.resolve():
        require(digest(raw) == PINS[name], "published artifact changed: " + name)
    return json.loads(raw)


def seal(directory):
    return run.fingerprint([load(directory, name) for name in ("plan", "frozen", "ablation")])


def checks(roots, directory, execute):
    plan, frozen, control, grades, report = [
        load(directory, name) for name in ("plan", "frozen", "ablation", "grades", "report")
    ]
    if execute:
        score.same(score.grade(roots, plan, frozen, control, execute=True), grades)
    score.same(score.report(plan, frozen, control, grades), report)
    return report


def explain(roots, directory, key, arm):
    """Reconstruct each attempted diff from local, committed parent bytes."""
    plan, frozen, control, grades, report = [
        load(directory, name) for name in ("plan", "frozen", "ablation", "grades", "report")
    ]
    score.same(score.report(plan, frozen, control, grades), report)
    profiles, arms = score.check(plan, frozen, control)
    require(arm in arms and key in run.CASES, "unknown arm or task")
    task = next(t for t in run.tasks() if t["id"] == key)
    item = run.public(roots, task, plan["controls"][key])
    row = arms[arm]["runs"][key]
    diffs, sources = [], []

    def replay(candidate, index):
        sources.append(candidate.code)
        diff = unified_diff(
            item.source.splitlines(),
            candidate.code.splitlines(),
            "parent",
            "candidate",
            lineterm="",
            n=1,
        )
        diffs.append("\n".join(diff))
        return row["attempts"][index]["events"]

    if arm == score.CONTROL:
        checked, _ = score.baseline(item, replay)
    else:
        profile = next(p for p in profiles if p.arm == arm)
        checked, _ = run.solve(item, run.models.transport(profile), arm, row["turn"], replay)
    score.match_replay(checked, row, sources)
    print(task["repo"], task["parent"], task["path"], task["symbol"])
    print(item.issue)
    for idx in run.ft.failures(item.trace, item.expected):
        events = item.trace[idx]["events"]
        print("public", idx, "->", item.trace[idx]["value"], "expected", item.expected[idx])
        print(
            "path",
            " ".join(
                str(line) + ("!" + error if error else "")
                for line, event, error in events
                if event != "return"
            ),
        )
    print("rank", [(r["at"], r["score"]) for r in item.rank[:6]])
    if row.get("error"):
        print("rejected model edit", row["error"])
    for i, (a, diff) in enumerate(zip(row["attempts"], diffs, strict=True)):
        print(
            "selected" if i == row["selected"] else "alternative",
            i,
            a["origin"],
            a["family"],
            "failed",
            a["failed"],
            "regressed",
            a["regressed"],
        )
        print(diff)
    print(json.dumps(report["outcomes"][key][arm]))


def profiles(args):
    lineup = run.models.BASELINES
    if args.coder:
        lineup += (run.models.Profile("coder", *args.coder),)
    for p in lineup:
        client = run.models.transport(p, args.model_root if p.arm == "coder" else None)
        client._mounts(p.arm)
    return lineup


def repeat(args, roots):
    lineup = profiles(args)
    plan = load(run.EV, "plan")
    run.validate(plan)
    plan["protocol"] = run.protocol(lineup)
    run.validate(plan)
    for t in run.tasks():
        score.same(run.controls(run.repo(roots, t), t), plan["controls"][t["id"]])
    directory = args.output
    directory.mkdir()
    save_new(directory / "plan.json", plan)
    save_new(directory / "ablation.json", score.ablate(roots, plan))
    result = asyncio.run(run.collect(roots, plan, directory / "ledger", args.model_root))
    save_new(directory / "frozen.json", result)
    print("seal", seal(directory))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=["recount", "verify", "preflight", "repeat", "grade", "explain"]
    )
    parser.add_argument("--task", choices=list(run.CASES))
    parser.add_argument("--arm", choices=["q8", "r32", "coder", score.CONTROL])
    parser.add_argument("--repos", nargs=3, type=Path, metavar=("COMFY", "CLAW", "SKILLS"))
    parser.add_argument("--coder", nargs=2, metavar=("LOCAL_TAG", "MANIFEST_SHA256"))
    parser.add_argument(
        "--model-root", type=Path, help="Local Ollama models root for the optional coder only"
    )
    parser.add_argument("--output", type=Path, help="Separate directory for a repeat")
    parser.add_argument("--seal", help="Repeat seal printed by repeat")
    args = parser.parse_args()
    if args.model_root and not args.coder:
        parser.error("--model-root requires --coder")
    if args.coder and args.action not in ("preflight", "repeat"):
        parser.error("new profiles require preflight or repeat")
    if args.action == "preflight":
        for profile in profiles(args):
            print(profile.arm, profile.name, profile.pin, "locally mounted files checked")
        return
    if not args.repos and args.action != "recount":
        parser.error("--repos required")
    roots = dict(zip(NAMES, args.repos or []))
    if args.action == "explain":
        if not args.arm or not args.task:
            parser.error("explain requires --task and --arm")
        explain(roots, args.output or run.EV, args.task, args.arm)
        return
    if args.action in ("repeat", "grade"):
        if not args.output or args.output.resolve().is_relative_to(run.EV.resolve()):
            parser.error("--output must be separate from published evidence")
        if args.action == "repeat":
            repeat(args, roots)
            return
        require(args.seal and seal(args.output) == args.seal, "unapproved or changed repeat")
        plan, frozen, control = [load(args.output, k) for k in ("plan", "frozen", "ablation")]
        grades = score.grade(roots, plan, frozen, control, execute=True)
        report = score.report(plan, frozen, control, grades)
        save_new(args.output / "grades.json", grades)
        save_new(args.output / "report.json", report)
    else:
        report = checks(roots, args.output or run.EV, args.action == "verify")
    print(json.dumps({k: v for k, v in report.items() if k != "outcomes"}, indent=2))


if __name__ == "__main__":
    main()
