"""Development regression only. Hide observed outputs from six published Issue examples."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import aetheros_reproduce as triage
from scripts.aetheros_response_study import EV, read, write, same, fingerprint, digest

DEV = EV.parent / "r5-03" / "direct"


def as_issue(ticket):
    lines = [ticket["issue"]]
    for row in ticket["examples"]:
        args = json.dumps(row["args"], ensure_ascii=False)
        expected = (
            "raises " + row["expected_error"]
            if "expected_error" in row
            else json.dumps(row["expected"], ensure_ascii=False)
        )
        lines.append(args + " -> " + expected)
    return dict(issue="\n".join(lines))


def run(roots):
    records = {}
    for key, meta in read(DEV / "public.json")["tasks"].items():
        data = as_issue(read(DEV / "tickets" / (key + ".json")))
        source = str(roots / (meta["repo"] + ".git")) + "::" + meta["parent"]
        report, normalized = triage.diagnose(source, data)
        records[key] = dict(
            input=fingerprint(data),
            status=report["status"],
            site=report["confirmed"],
            examples=normalized["examples"] if normalized else None,
            trace=report.get("observations"),
        )
        print(key, report["status"], flush=True)
    return records


def count(data):
    tasks = read(DEV / "controls.json")["tasks"]
    same(sorted(data), sorted(tasks))
    hits = []
    for key, row in data.items():
        ticket = read(DEV / "tickets" / (key + ".json"))
        same(row["input"], fingerprint(as_issue(ticket)))
        if row["site"]:
            task = tasks[key]
            same(row["status"], "located")
            if (
                row["site"][:2] == [task["path"], task["qualified"]]
                and row["trace"]
                and fingerprint(row["examples"]) == fingerprint(ticket["examples"])
            ):
                hits.append(key)
        else:
            same(row["examples"], None)
    return hits


def check_demo(data, record):
    """Check the linkage of the sanitized browser transcript to the development control."""
    same(record["version"], "R5-10")
    same(record["rollback"]["state"], "restored")
    summary = record["summary"]
    evidence = record["evidence"]
    same(summary["digest"], fingerprint(evidence))
    same(summary["patch"], digest(record["patch"].encode()))
    same(summary["patch"], evidence["patch"])
    same(summary["diagnosis"]["inferred"], 4)
    same(summary["diagnosis"]["confirmed"], data["F01"]["site"])
    same(summary["diagnosis"]["observations"], data["F01"]["trace"])
    same(fingerprint(record["ticket"]), data["F01"]["input"])
    same(record["normalized"]["examples"], data["F01"]["examples"])
    same(evidence["ticket"], fingerprint(vars(triage.issue.engine.parse(record["normalized"]))))
    for key, total in (("public", 4), ("independent", 8)):
        same(record["checks"][key]["total"], total)
        same(record["checks"][key]["passed"], True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--roots", type=Path)
    args = parser.parse_args()
    path = EV / "intake.json"
    if args.roots:
        data = run(args.roots)
        if path.exists():
            same(read(path), data)
        else:
            write(path, data)
    print("reproduced", count(read(path)))
    check_demo(read(path), read(EV / "workbench.json"))
