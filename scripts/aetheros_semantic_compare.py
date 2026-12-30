"""Compare model selection to always taking the first item from exactly the same menu."""

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import aetheros_semantic_score as score, aetheros_semantic_choice as choice
from aetheros.history.fourteen_score import same
from aetheros.history.admission import require

EV = score.EV / "choice"


async def run(roots, batch):
    cases = {}
    proposals = {}

    async def first(prompt):
        return {"pick": "1"}, None, None

    for scope in score.st.POPULATIONS:
        hits = score.st.locations(scope)
        for key, item in score.st.public(scope)["tickets"].items():
            other = batch["scopes"][scope]["tasks"][key]["rows"]
            if not other:
                continue
            repo, ticket = score.st.prior.base.protocol.inputs(roots, item)
            hit = hits[key]
            rows, p, _ = await choice.solve(repo, ticket, hit, first)
            (row,) = rows
            same(row["offered"], other[0]["offered"])
            require(row["executed"], "first option incomplete")
            if p:
                proposals[scope, key] = (choice.ctx.bundle(repo, hit, p["code"]), p["modules"])
            cases[scope + key] = row
    return dict(cases=cases, checks=score.evaluate(roots, proposals))


def compare(result, batch, report):
    pairs = score.Counter()
    table = {}
    eligible = {
        s + k
        for s, section in batch["scopes"].items()
        for k, t in section["tasks"].items()
        if t["rows"]
    }
    same(sorted(eligible), sorted(result["cases"]))
    for scope, folder in score.st.POPULATIONS.items():
        answer = score.read(score.st.prior.EV / folder / "controls.json")
        for key, hit in score.st.locations(scope).items():
            name = scope + key
            if name not in eligible:
                continue
            other = batch["scopes"][scope]["tasks"][key]["rows"][0]
            row = result["cases"][name]
            same(row["offered"], other["offered"])
            same(row["answer"], dict(pick="1"))
            same(row["error"] is None, name in result["checks"])
            first = False
            if name in result["checks"]:
                ctrl = answer["controls"][key]
                located = score.blind_score.located(
                    answer["tasks"][key], dict(choice=0, probes=[hit])
                )
                first = located and score.fingerprint(
                    result["checks"][name]["hidden"]
                ) == score.fingerprint([ctrl["after"][i] for i in ctrl["hidden"]])
            model = report["cases"][name]["held"]
            if other["answer"] == row["answer"]:
                same(row["patch"], other["patch"])
                same(model, first)
            pairs.update(
                eligible=1,
                first=int(first),
                model=int(model),
                model_only=int(model and not first),
                first_only=int(first and not model),
            )
            table[name] = dict(first=first, model=model)
    return dict(totals=dict(pairs), cases=table)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--roots", type=Path)
    args = parser.parse_args()
    archive = score.read(EV / "batch.json")
    if args.roots:
        roots = {p.stem: p for p in args.roots.glob("*.git")}
        data = asyncio.run(run(roots, archive))
        score.write(EV / "first.json", data)
    data = score.read(EV / "first.json")
    report = compare(data, archive, score.read(EV / "report.json"))
    if args.roots:
        score.write(EV / "comparison.json", report)
    same(score.read(EV / "comparison.json"), report)
    print(report["totals"])
