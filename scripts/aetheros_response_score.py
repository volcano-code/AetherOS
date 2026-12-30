"""Seal all public decisions before opening disjoint inputs, locations and native tests."""

import argparse
import asyncio
from collections import Counter
from dataclasses import replace
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import aetheros_response_study as st
from scripts.aetheros_response_study import EV, engine, read, write, same, require, fingerprint
from scripts import aetheros_portfolio_score as core
from aetheros.history import reliable_native as native
from aetheros.history.admit_runner import hashes
from scripts.aetheros_contrast_report import sign

BASE = "ae3f7356ca5c3373de6188594e723bb1d6986271"


async def reconstruct(roots, tickets, plan, batch, execute):
    profile = engine.contrast.models.Profile(**plan["model"])
    client = st.long_agent.transport(profile)
    programs = {}
    for k, item in tickets.items():
        record = batch["cases"][k]
        turns = iter(r["turn"] for r in record["rows"])

        async def ask(prompt):
            t = next(turns)
            return (*client.verify(prompt, t, profile.arm), t)

        _, programs[k] = await st.case(roots, item, ask, record, execute)
        same(list(turns), [])
        print("replayed", k, flush=True)
    return programs


def grade(roots, tickets, answers, programs, deps, plan):
    same(st.dependency_hash(deps), plan["deps"])

    def augment(p, name):
        if name != "packaging":
            return p
        files = st.dependencies(deps)
        require(not files.keys() & p.deps.keys(), "dependency overlap")
        combined = p.deps | files
        return replace(
            p,
            deps=combined,
            description=dict(p.description, dependency_digest=fingerprint(hashes(combined))),
        )

    enriched = {k: dict(t, actual=answers[k]["actual"]) for k, t in tickets.items()}
    return core.grade(roots, enriched, answers, programs, base=BASE, augment=augment)


def validate_turns(case):
    attempts = case["arms"]["hybrid"]["attempts"]
    rules = case["arms"]["rules"]["attempts"]
    prefix = rules[: engine.LIMIT - 2]
    same(attempts[: len(prefix)], prefix)
    same([a for a in attempts if a["origin"] == "rules"], prefix)
    for arm in case["arms"].values():
        require(
            all(a["error"] and a["executed"] for a in arm["attempts"][:-1]),
            "continued after terminal result",
        )
    rows = case["rows"]
    if rows:
        require(all(a["executed"] and a["error"] for a in prefix), "model after terminal result")
    for n, r in enumerate(rows, 1):
        selected = [a for a in attempts if a["round"] == n]
        require(len(selected) <= 1, "duplicate model trial")
        same(r["selected"], [a["selected"] for a in selected])
        same(r["executed"], bool(selected and selected[0]["executed"]))
        if selected and n < len(rows):
            require(selected[0]["executed"] and selected[0]["error"], "unexpected retry")
    for a in attempts[len(prefix) :]:
        require(1 <= a["round"] <= len(rows) and a["origin"] == "model", "unattributed edit")


def recount(plan, tickets, answers, batch, checks):
    same(st.policy(), plan["policy"])
    same(plan["held"], fingerprint(answers))
    same(batch["plan"], fingerprint(plan))
    for data in [batch["cases"], answers, checks]:
        same(sorted(data), sorted(tickets))
    session = batch["session"]
    require(
        session["removed"] and session["exited"] and session["arm"] == plan["model"]["arm"],
        "bad session",
    )
    totals = {a: Counter() for a in engine.ARMS}
    common = Counter()
    cases = {}
    for k, item in tickets.items():
        ans = answers[k]
        require(
            ans["before"] != ans["after"]
            and len(ans["before"]) == len(ans["after"]) == len(ans["inputs"])
            and not set(map(fingerprint, item["inputs"])) & set(map(fingerprint, ans["inputs"])),
            "invalid holdout",
        )
        case = batch["cases"][k]
        same(list(case["arms"]), list(engine.ARMS))
        probes = case["probes"]
        require(len(probes) <= 8 and not any(p["match"] for p in probes[:-1]), "probe budget")
        hit = bool(probes and probes[-1]["match"])
        same(bool(case["info"]), hit)
        located = hit and all(probes[-1]["cite"][q] == ans[q] for q in ("path", "symbol"))
        rows = case["rows"]
        require(len(rows) <= 2 * int(hit), "turn budget")
        validate_turns(case)
        reproduced = hit and fingerprint(case["info"]["actual"]) == fingerprint(ans["actual"])
        located = located and reproduced
        common.update(
            tasks=1,
            matched=int(hit),
            reproduced=int(reproduced),
            located=int(located),
            requests=len(rows),
            retried=int(len(rows) > 1),
        )
        for r in rows:
            t = r["turn"]
            same(t["model"], plan["model"]["pin"])
            same(t["version"], session["version"])
            same(t["sha256"], fingerprint({q: v for q, v in t.items() if q != "sha256"}))
            u = t["usage"]
            same(u["total_tokens"], u["prompt_tokens"] + u["completion_tokens"])
            common.update(tokens=u["total_tokens"], elapsed_ms=t["elapsed_ms"])
        check = checks[k]
        same(sorted(check["held"]), sorted(a for a, v in case["arms"].items() if v["diff"]))
        outcomes = {}
        for a, d in case["arms"].items():
            origin = core.audit_arm(d, item, a, engine.LIMIT)
            attempts = d["attempts"]
            require(
                (hit or not attempts) and (rows or all(v["origin"] == "rules" for v in attempts)),
                "unattributed attempt",
            )
            public = bool(origin)
            held = public and located and fingerprint(check["held"][a]) == fingerprint(ans["after"])
            verdict = "not_submitted"
            if public:
                rec = check["native"]
                verdict = rec["problem"] or native.verdict(rec["groups"], a)
            strict = held and verdict == "passed"
            runs = sum(v["executed"] for v in attempts)
            outcomes[a] = dict(
                origin=origin, runs=runs, public=public, held=held, native=verdict, strict=strict
            )
            totals[a].update(
                runs=runs,
                executed_tasks=int(runs > 0),
                multiple=int(runs > 1),
                public=int(public),
                held=int(held),
                strict=int(strict),
            )
        cases[k] = dict(located=located, arms=outcomes)
    pairs = {}
    for a in ("hybrid",):
        pairs[a] = {}
        for field in ("held", "strict"):
            wins = sum(
                r["arms"][a][field] and not r["arms"]["rules"][field] for r in cases.values()
            )
            losses = sum(
                not r["arms"][a][field] and r["arms"]["rules"][field] for r in cases.values()
            )
            pairs[a][field] = dict(wins=wins, losses=losses, p=sign(wins, losses))
    return dict(
        batch=fingerprint(batch),
        checks=fingerprint(checks),
        common=dict(common),
        totals={a: dict(t) for a, t in totals.items()},
        pairs=pairs,
        cases=cases,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("op", choices=["seal", "grade", "verify", "replay"])
    for name in ("roots", "out", "answers", "deps"):
        p.add_argument("--" + name, type=Path)
    p.add_argument("--execute", action="store_true")
    args = p.parse_args()
    plan = read(EV / "plan.json")
    same(plan["policy"], st.policy())
    tickets = read(EV / "tickets.json")
    if args.op == "seal":
        write(EV / "batch.json", core.seal(args.out, plan, tickets))
        return
    batch = read(EV / "batch.json")
    answers = read(args.answers if args.op == "grade" else EV / "answers.json")
    same(fingerprint(answers), plan["held"])
    if args.op in ("grade", "replay"):
        programs = asyncio.run(reconstruct(args.roots, tickets, plan, batch, args.execute))
        if args.op == "grade" or args.execute:
            checks = grade(args.roots, tickets, answers, programs, args.deps, plan)
            if args.op == "grade":
                report = recount(plan, tickets, answers, batch, checks)
                for name, data in [("answers", answers), ("checks", checks), ("report", report)]:
                    write(EV / (name + ".json"), data)
            else:
                same(read(EV / "checks.json"), checks)
    report = recount(plan, tickets, answers, batch, read(EV / "checks.json"))
    same(report, read(EV / "report.json"))
    print(report["common"], report["totals"], report["pairs"])


if __name__ == "__main__":
    main()
