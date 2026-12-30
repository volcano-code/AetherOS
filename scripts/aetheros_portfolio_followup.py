"""Supplementary, public-feedback experiment. No changes to the registered primary score."""

import argparse
import asyncio
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import aetheros_portfolio_score as score, aetheros_portfolio_retry as retry
from scripts.aetheros_portfolio_study import (
    EV,
    engine,
    read,
    write,
    same,
    require,
    fingerprint,
    digest,
    Witness,
    MODEL,
    long_agent,
    autopilot,
    inputs,
)

ARMS = ("rules", "hybrid")


def eligible(record, arm):
    branch = record["arms"][arm]
    return bool(
        record["info"] and not branch["diff"] and all(r["executed"] for r in branch["attempts"])
    )


def binding(batch):
    return dict(
        version=retry.VERSION,
        first=fingerprint(batch),
        policy=digest(Path(retry.__file__).read_bytes()),
        runner=digest(Path(__file__).read_bytes()),
    )


async def run(roots, tickets, batch, ask, archive=None):
    results = {}
    programs = {}
    for key, item in tickets.items():
        record = batch["cases"][key]
        repo, ticket = inputs(roots, item)
        results[key] = {}
        programs[key] = {}
        for arm in ARMS:
            if not eligible(record, arm):
                continue
            trace = Witness(None, record["calls"][: len(record["probes"])])
            _, hit = engine.locate(repo, ticket, trace)
            trace.close()
            prior = archive["cases"][key][arm] if archive else None
            witness = Witness(engine.prior.ctx.spectrum, prior["calls"] if prior else None)
            if prior:
                turns = iter(r["turn"] for r in prior["rows"])

            async def replay(prompt):
                turn = next(turns)
                return (*long_agent.transport(MODEL).verify(prompt, turn, MODEL.arm), turn)

            invoke = replay if prior else ask
            rows, result, p = await retry.correct(
                repo,
                ticket,
                hit,
                record["info"],
                record["arms"][arm]["attempts"],
                record["rows"] if arm == "hybrid" else [],
                invoke if arm == "hybrid" else None,
                witness,
            )
            row = dict(result, rows=rows, calls=witness.close(), diff=p["diff"] if p else None)
            if prior:
                same(list(turns), [])
                same(row, prior)
            results[key][arm] = row
            if p:
                programs[key][arm] = (engine.prior.ctx.bundle(repo, hit, p["code"]), p["modules"])
            print(key, arm, len(result["attempts"]), bool(p), flush=True)
    return results, programs


async def generate(roots, tickets, batch):
    client = long_agent.transport(MODEL)
    async with client.session(MODEL.arm) as (complete, session):
        cases, _ = await run(
            roots, tickets, batch, autopilot.requester(client, MODEL.arm, complete)
        )
    return dict(binding=binding(batch), session=session, cases=cases)


def summarize(tickets, batch, archive, answers, checks, main):
    same(binding(batch), archive["binding"])
    session = archive["session"]
    require(
        session["removed"] and session["exited"] and session["arm"] == MODEL.arm,
        "session incomplete",
    )
    counts = {a: Counter() for a in ARMS}
    cases = {}
    for k, item in tickets.items():
        cases[k] = {}
        record = batch["cases"][k]
        extra = archive["cases"][k]
        same(sorted(extra), sorted(a for a in ARMS if eligible(record, a)))
        for arm in ARMS:
            original = main["cases"][k]["arms"][arm]
            result = dict(original)
            if arm in extra:
                row = extra[arm]
                counts[arm].update(revisited=1, requests=len(row["rows"]))
                require(len(row["rows"]) <= int(arm == "hybrid"), "retry budget")
                for r in row["rows"]:
                    t = r["turn"]
                    same(t["model"], MODEL.pin)
                    same(t["version"], session["version"])
                    same(t["sha256"], fingerprint({k: v for k, v in t.items() if k != "sha256"}))
                prev = {r["patch"] for r in record["arms"][arm]["attempts"]}
                require(not any(r["patch"] in prev for r in row["attempts"]), "repeated patch")
                origin = score.audit_arm(row, item, arm)
                result["runs"] += sum(r["executed"] for r in row["attempts"])
                if origin:
                    held = main["cases"][k]["located"] and fingerprint(
                        checks[k]["held"][arm]
                    ) == fingerprint(answers[k]["after"])
                    rec = checks[k]["native"]
                    status = rec["problem"] or score.native.verdict(rec["groups"], arm)
                    result.update(
                        public=True,
                        origin=origin,
                        held=held,
                        native=status,
                        strict=held and status == "passed",
                    )
            cases[k][arm] = result
            for key in ("runs", "public", "held", "strict"):
                counts[arm][key] += int(result[key])
    return dict(
        archive=fingerprint(archive),
        checks=fingerprint(checks),
        totals={a: dict(t) for a, t in counts.items()},
        cases=cases,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("op", choices=["generate", "grade", "verify"])
    parser.add_argument("--roots", type=Path)
    args = parser.parse_args()
    batch = read(EV / "batch.json")
    tickets = read(EV / "tickets.json")
    same(read(EV / "plan.json")["model"]["pin"], MODEL.pin)
    if args.op == "generate":
        write(EV / "retry.json", asyncio.run(generate(args.roots, tickets, batch)))
        return
    archive = read(EV / "retry.json")
    if args.op == "grade":
        _, programs = asyncio.run(run(args.roots, tickets, batch, None, archive))
        active = {k: t for k, t in tickets.items() if programs[k]}
        checks = score.grade(args.roots, active, read(EV / "answers.json"), programs)
        write(EV / "retry-checks.json", checks)
    report = summarize(
        tickets,
        batch,
        archive,
        read(EV / "answers.json"),
        read(EV / "retry-checks.json"),
        read(EV / "report.json"),
    )
    if args.op == "grade":
        write(EV / "retry-report.json", report)
    same(read(EV / "retry-report.json"), report)
    print(report["totals"])


if __name__ == "__main__":
    main()
