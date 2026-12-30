"""R5-08. Seal every arm before grading unseen differential inputs and upstream tests."""

import argparse
import asyncio
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import aetheros_contrast_study as study
from scripts.aetheros_contrast_study import (
    EV,
    agent,
    read,
    write,
    require,
    same,
    fingerprint,
    Witness,
)
from aetheros.history import causal_native, thirteen_oracle as oracle
from aetheros.workbench.local_repository import git


def profiles(plan):
    models = [agent.models.Profile(**p) for p in plan["models"]]
    same(
        [p.arm for p in models],
        ["q8", "r32"] + (["coder"] if plan["coder"] == "registered" else []),
    )
    return {p.arm: p for p in models}


def seal(out, plan, tickets):
    arms = profiles(plan)
    paths = {k + ".json" for k in tickets} | {a + "-session.json" for a in arms}
    paths.update(a + "-" + k + ".json" for a in ["rules", *arms] for k in tickets)
    same(sorted(p.name for p in out.iterdir()), sorted(paths))
    cases = {}
    for key in tickets:
        cases[key] = dict(
            public=read(out / (key + ".json")),
            arms={a: read(out / (a + "-" + key + ".json")) for a in ["rules", *arms]},
        )
    return dict(
        plan=fingerprint(plan),
        cases=cases,
        sessions={a: read(out / (a + "-session.json")) for a in arms},
    )


async def reconstruct(roots, tickets, batch, plan, execute):
    proposals = {}
    arms = profiles(plan)
    for key, item in tickets.items():
        case = batch["cases"][key]
        repo, ticket, hit = study.load(roots, item)
        run = agent.prior.ctx.spectrum if execute else None
        trace = Witness(run, case["public"]["calls"])
        info = study.prepare(repo, ticket, hit, trace)
        trace.close()
        same(info, case["public"]["info"])
        for arm, record in case["arms"].items():
            trace = Witness(run, record["calls"])
            turns = iter(r["turn"] for r in record["rows"] if "turn" in r)

            async def ask(prompt):
                turn = next(turns)
                client = study.long_agent.transport(arms[arm])
                return (*client.verify(prompt, turn, arm), turn)

            rows, p = await agent.decide(
                repo, ticket, hit, info, None if arm == "rules" else ask, trace
            )
            same(list(turns), [])
            same(record, dict(rows=rows, calls=trace.close(), diff=p["diff"] if p else None))
            if p:
                proposals[key, arm] = (agent.prior.ctx.bundle(repo, hit, p["code"]), p["modules"])
        print("replay", key, flush=True)
    return proposals


def grade(roots, tickets, answers, proposals):
    checks = {}
    for key, item in tickets.items():
        ans = answers[key]
        root = roots / (item["repo"] + ".git")
        same(git(root, "rev-parse", ans["fixed"] + "^").decode().strip(), item["parent"])
        repo, ticket, hit = study.load(roots, item)
        fixed, _, site = study.load(roots, dict(item, parent=ans["fixed"]))
        driver = ticket.driver(hit["sites"]["A"])
        for r, h, expected, hidden in [
            (repo, hit, ticket.actual, ans["before"]),
            (fixed, site, ticket.expected, ans["after"]),
        ]:
            code = agent.prior.ctx.bundle(r, h, {})
            same(oracle.observe(code, driver, ticket.inputs + ans["inputs"]), expected + hidden)
        active = {a: p for (k, a), p in proposals.items() if k == key}
        checks[key] = dict(
            held={a: oracle.observe(p[0], driver, ans["inputs"]) for a, p in active.items()},
            native=causal_native.suites(
                root,
                dict(parent=item["parent"], fixed=ans["fixed"]),
                {a: p[1] for a, p in active.items()},
            )
            if active
            else None,
        )
        print("grade", key, list(active), flush=True)
    return checks


def recount(tickets, answers, batch, plan, checks):
    same(plan["policy"], study.policy())
    same(batch["plan"], fingerprint(plan))
    same(fingerprint(answers), plan["held"])
    same(list(batch["cases"]), list(tickets))
    same(sorted(checks), sorted(tickets))
    arms = profiles(plan)
    same(sorted(batch["sessions"]), sorted(arms))
    for a, session in batch["sessions"].items():
        require(session["exited"] and session["removed"] and session["arm"] == a, "session failed")
    totals = {a: Counter() for a in ["rules", *arms]}
    cases = {}
    for key, item in tickets.items():
        ans = answers[key]
        require(
            ans["before"] != ans["after"]
            and len(ans["before"]) == len(ans["after"]) == len(ans["inputs"]),
            "bad oracle",
        )
        require(
            not set(map(fingerprint, ans["inputs"])) & set(map(fingerprint, item["inputs"])),
            "overlap",
        )
        case = batch["cases"][key]
        same(list(case["arms"]), list(totals))
        check = checks[key]
        same(sorted(check["held"]), sorted(a for a, d in case["arms"].items() if d["diff"]))
        cases[key] = {}
        for a, d in case["arms"].items():
            t = totals[a]
            rows = d["rows"]
            require(len(rows) <= 1 and len(d["calls"]) <= 1, "budget exceeded")
            done = bool(rows and rows[0]["executed"])
            submitted = bool(d["diff"])
            same(submitted, done and rows[0]["error"] is None)
            t.update(tasks=1, executed=int(done), public=int(submitted))
            if rows:
                row = rows[0]
                if a != "rules":
                    turn = row["turn"]
                    same(turn["version"], batch["sessions"][a]["version"])
                    same(turn["model"], arms[a].pin)
                    same(
                        turn["sha256"],
                        fingerprint({k: v for k, v in turn.items() if k != "sha256"}),
                    )
                    usage = turn["usage"]
                    same(usage["total_tokens"], usage["prompt_tokens"] + usage["completion_tokens"])
                    t.update(
                        requests=1, tokens=usage["total_tokens"], elapsed_ms=turn["elapsed_ms"]
                    )
                else:
                    require("turn" not in row, "model in rules")
                if row.get("selected"):
                    same(len(d["calls"]), 1)
                    same(d["calls"][0]["observed"], row["observed"])
                    same(
                        done,
                        agent.base.search.previous._confirmed(row["observed"], len(item["inputs"])),
                    )
                else:
                    require(not done and not d["calls"], "unaccounted execution")
                if done:
                    values = [v["value"] for v in row["observed"]]
                    same(submitted, fingerprint(values) == fingerprint(item["expected"]))
                    same(row["feedback"]["outcomes"], fingerprint(values))
            else:
                require(not d["calls"], "unexpected trace")
            native = "not_submitted"
            held = False
            if submitted:
                same(row["patch"], fingerprint(d["diff"]))
                held = fingerprint(check["held"][a]) == fingerprint(ans["after"])
                rec = check["native"]
                native = rec["problem"] or causal_native.native.verdict(rec["groups"], a)
            strict = held and native == "passed"
            t.update(held=int(held), strict=int(strict))
            cases[key][a] = dict(
                error=rows[0]["error"] if rows else "no_candidate",
                executed=done,
                public=submitted,
                held=held,
                native=native,
                strict=strict,
            )
    pairs = {}
    for a in arms:
        pairs[a] = {
            k: dict(
                wins=sum(c[a][k] and not c["rules"][k] for c in cases.values()),
                losses=sum(c["rules"][k] and not c[a][k] for c in cases.values()),
            )
            for k in ["held", "strict"]
        }
    return dict(
        batch=fingerprint(batch),
        checks=fingerprint(checks),
        totals={a: dict(t) for a, t in totals.items()},
        pairs=pairs,
        cases=cases,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("op", choices=["seal", "grade", "replay", "verify"])
    for flag in ["roots", "out", "answers"]:
        p.add_argument("--" + flag, type=Path)
    p.add_argument("--execute", action="store_true")
    args = p.parse_args()
    plan = read(EV / "plan.json")
    same(plan["policy"], study.policy())
    tickets = read(EV / "tickets.json")
    if args.op == "seal":
        write(EV / "batch.json", seal(args.out, plan, tickets))
        return
    batch = read(EV / "batch.json")
    answers = read(args.answers if args.op == "grade" else EV / "answers.json")
    same(fingerprint(answers), plan["held"])
    if args.op in ("grade", "replay"):
        proposals = asyncio.run(reconstruct(args.roots, tickets, batch, plan, args.execute))
        if args.op == "grade" or args.execute:
            checks = grade(args.roots, tickets, answers, proposals)
            if args.op == "grade":
                report = recount(tickets, answers, batch, plan, checks)
                for name, data in [("answers", answers), ("checks", checks), ("report", report)]:
                    write(EV / (name + ".json"), data)
            else:
                same(checks, read(EV / "checks.json"))
    result = recount(tickets, answers, batch, plan, read(EV / "checks.json"))
    same(result, read(EV / "report.json"))
    print(result["totals"], result["pairs"])


if __name__ == "__main__":
    main()
