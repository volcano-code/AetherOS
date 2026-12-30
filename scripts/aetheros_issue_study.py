"""Re-probe disclosed A-D development tasks. Read labels after localization."""

import sys
import json
import warnings
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import aetheros_issue as lab
from aetheros.workbench.autopilot import Ticket

BASE = Path(__file__).resolve().parents[1] / "docs/evidence/r5-03"


def read(p):
    return json.loads(p.read_bytes())


def task(args):
    g, k, root = args
    warnings.simplefilter("ignore", SyntaxWarning)
    d = BASE / g
    data = read(d / "public.json")
    record = read(d / "frozen.json")["records"][k]
    if g == "direct":
        t = data["tasks"][k]
        ticket = lab.engine.parse(read(d / "tickets" / (k + ".json")))
        record = record["arms"]["adaptive"]["evidence"]
    else:
        t = data["tickets"][k]
        ticket = Ticket(
            **{key: t[key] for key in ("issue", "inputs", "actual", "expected", "adapter")}
        )
    repo = lab.engine.Repository.open(str(root / (t["repo"] + ".git")) + "::" + t["parent"])
    out = lab.locate(repo, ticket, record["encoder"])
    return dict(group=g, key=k, **out)


def score(rows):
    for row in rows:
        task = read(BASE / row["group"] / "controls.json")["tasks"][row["key"]]
        target = [task["path"], task["qualified"]]
        row["recalled"] = any(s[:2] == target for s in row["top"])
        row["hit"] = bool(row["confirmed"] and row["confirmed"][:2] == target)
    return rows


if __name__ == "__main__":
    root = Path(sys.argv[1]).resolve()
    tasks = [
        (g, f"F{i:02}", root)
        for g in ("direct", "holdout", "search", "transfer")
        for i in range(1, 7 if g == "direct" else 11)
    ]
    with ProcessPoolExecutor(4) as workers:
        rows = []
        for r in workers.map(task, tasks):
            rows.append(r)
            print(r["group"], r["key"], r["status"], r["confirmed"], flush=True)
    with Path(sys.argv[2]).open("x") as out:
        json.dump(score(rows), out, indent=2)
