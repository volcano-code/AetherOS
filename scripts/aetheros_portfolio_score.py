"""Seal all public decisions before opening disjoint inputs, locations and native tests."""

import argparse
import asyncio
from collections import Counter
from dataclasses import replace
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import aetheros_portfolio_study as st
from scripts.aetheros_portfolio_study import EV, engine, read, write, same, require, fingerprint
from scripts.aetheros_contrast_history import old_ids, patchid
from scripts.aetheros_contrast_native import adapted, supplement, native_snapshot
from scripts.aetheros_contrast_report import sign
from aetheros.workbench.local_repository import git
from aetheros.history import reliable_native as native, thirteen_oracle as oracle

BASE = "c4bf75c34653607f9bf26e20caa23e0ac31a6124"


def seal(out, plan, tickets):
    same(
        sorted(p.name for p in out.iterdir()),
        sorted([k + ".json" for k in tickets] + ["session.json"]),
    )
    return dict(
        plan=fingerprint(plan),
        session=read(out / "session.json"),
        cases={k: read(out / (k + ".json")) for k in tickets},
    )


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


def upstream(root, item, answer, active, *, augment=None):
    specs = [str(root) + "::" + v for v in (item["parent"], answer["fixed"])]
    a, b = map(st.Repository.open, specs)
    try:
        reg = native_snapshot.Registry({a.key: specs[0], b.key: specs[1]}, [a, b])
        targets = native.changed(a.files, b.files)
        plans = {}
        for selector in targets:
            p = reg.compare(a.key, b.key, selector.partition("::")[0])
            plans[selector] = supplement(
                replace(p, description=dict(p.description, suite=selector)), item["repo"]
            )
    except (SyntaxError, ValueError, RecursionError):
        return dict(problem="unsupported_snapshot", groups={})
    if augment:
        plans = {key: augment(plan, item["repo"]) for key, plan in plans.items()}
    runner = adapted()
    groups = {}
    for selector, plan in plans.items():
        sources = dict(parent=plan.parent, reference=plan.reference)
        for arm, (_, changes) in active.items():
            require(changes and changes.keys() <= plan.parent.keys(), "non-source change")
            sources[arm] = plan.parent | changes
        groups[selector] = {}
        for arm, files in sources.items():
            row = runner.run(plan, files)
            require(row.get("exited") and row.get("cleaned"), "unconfirmed execution")
            groups[selector][arm] = {
                k: v for k, v in row.items() if k not in ("exited", "cleaned", "duration_ms", "run")
            }
    return dict(problem=None, groups=groups)


def grade(roots, tickets, answers, programs, *, base=BASE, augment=None):
    old = old_ids(base)
    previous = {}
    seen = set()
    checks = {}
    for k, item in tickets.items():
        ans = answers[k]
        name = item["repo"]
        root = roots / (name + ".git")
        if name not in previous:
            commits = set(git(root, "rev-list", "--all", "--no-merges").decode().splitlines())
            previous[name] = {patchid(root, c) for c in sorted(old & commits)}
        fixed = ans["fixed"]
        same(git(root, "rev-parse", fixed + "^").decode().strip(), item["parent"])
        value = patchid(root, fixed)
        require(
            fixed not in old
            and item["parent"] not in old
            and value
            and value not in seen
            and value not in previous[name],
            "history overlap",
        )
        seen.add(value)
        for pin, public, hidden in [
            (item["parent"], item["actual"], ans["before"]),
            (fixed, item["expected"], ans["after"]),
        ]:
            repo, ticket = st.inputs(roots, dict(item, parent=pin))
            (cite,) = [
                c
                for c, *_ in repo.index
                if (c["path"], c["symbol"]) == (ans["path"], ans["symbol"])
            ]
            driver = ticket.driver(cite)
            same(
                oracle.observe(engine.source(repo, cite), driver, ticket.inputs + ans["inputs"]),
                public + hidden,
            )
        active = programs[k]
        checks[k] = dict(
            patchid=value,
            held={
                a: oracle.observe(code, driver, ans["inputs"]) for a, (code, _) in active.items()
            },
            native=upstream(root, item, ans, active, augment=augment) if active else None,
        )
        print("graded", k, list(active), flush=True)
    return checks


def audit_arm(record, item, arm, limit=engine.LIMIT):
    attempts = record["attempts"]
    require(
        len(attempts) <= limit and len({r["patch"] for r in attempts}) == len(attempts),
        "candidate budget or duplicate",
    )
    passed = []
    for i, row in enumerate(attempts):
        require(
            row["origin"] in ("rules", "model") and (arm == "hybrid" or arm == row["origin"]),
            "wrong origin",
        )
        same(
            row["executed"],
            engine.base.search.previous._confirmed(row["observed"], len(item["inputs"])),
        )
        if not row["executed"]:
            same(i, len(attempts) - 1)
            same(row["error"], "incomplete_execution")
            passed = []
        else:
            outcomes = [v["value"] for v in row["observed"]]
            same(row["feedback"]["outcomes"], fingerprint(outcomes))
            same(not row["error"], fingerprint(outcomes) == fingerprint(item["expected"]))
            if not row["error"]:
                passed.append((row["cost"], i))
    idx = min(passed)[1] if passed else None
    same(idx, record["choice"])
    same(idx is not None, bool(record["diff"]))
    if idx is not None:
        same(attempts[idx]["patch"], fingerprint(record["diff"]))
        return attempts[idx]["origin"]
    return None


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
        require(len(rows) <= int(hit), "turn budget")
        common.update(tasks=1, reproduced=int(hit), located=int(located), requests=len(rows))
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
            origin = audit_arm(d, item, a)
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
    for a in ("model", "hybrid"):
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
    for name in ("roots", "out", "answers"):
        p.add_argument("--" + name, type=Path)
    p.add_argument("--execute", action="store_true")
    args = p.parse_args()
    plan = read(EV / "plan.json")
    same(plan["policy"], st.policy())
    tickets = read(EV / "tickets.json")
    if args.op == "seal":
        write(EV / "batch.json", seal(args.out, plan, tickets))
        return
    batch = read(EV / "batch.json")
    answers = read(args.answers if args.op == "grade" else EV / "answers.json")
    same(fingerprint(answers), plan["held"])
    if args.op in ("grade", "replay"):
        programs = asyncio.run(reconstruct(args.roots, tickets, plan, batch, args.execute))
        if args.op == "grade" or args.execute:
            checks = grade(args.roots, tickets, answers, programs)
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
