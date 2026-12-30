"""Prepare private replay inputs from the six disclosed D tickets. Never run a model."""

import argparse
import json
from pathlib import Path

D = Path(__file__).resolve().parents[1] / "docs/evidence/r5-03/direct"


def write(path, data):
    with path.open("x") as file:
        json.dump(data, file, indent=2, ensure_ascii=False)


def prepare(roots, out):
    tickets = json.loads((D / "public.json").read_bytes())["tasks"]
    records = json.loads((D / "frozen.json").read_bytes())["records"]
    answer = json.loads((D / "controls.json").read_bytes())
    jobs = []
    out.mkdir(mode=0o700)
    for key, t in tickets.items():
        repo = (roots / (t["repo"] + ".git")).resolve(strict=True)
        slot = records[key]["arms"]["adaptive"]
        folder = out / key
        folder.mkdir()
        write(folder / "evidence.json", slot["evidence"])
        if slot["patch"]:
            (folder / "proposal.patch").write_text(slot["patch"])
        task = answer["tasks"][key]
        checks = answer["controls"][key]
        job = dict(
            source=str(repo) + "::" + t["parent"],
            ticket=str(D / "tickets" / (key + ".json")),
            output=str(folder),
            digest=slot["summary"]["digest"],
            contract=dict(
                path=task["path"],
                symbol=task["symbol"],
                rows=checks["rows"][4:],
                after=checks["after"][4:],
            ),
        )
        jobs.append(job)
        write(out / (key + ".json"), job)
    write(out / "batch.json", jobs)
    live = dict(jobs[0], output=str(out / "new"))
    del live["digest"]
    write(out / "live.json", live)
    return jobs


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    prepare(args.roots, args.output.resolve())
