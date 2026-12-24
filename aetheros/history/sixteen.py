"""Separate differential admission, one-shot public search, and independent grading."""

from dataclasses import asdict
import json
from pathlib import Path

from aetheros.workbench import autopilot as agent
from aetheros.workbench import linked_agent as linked
from aetheros.workbench.local_repository import Repository
from .admission import require, save_new
from .admit_runner import fingerprint
from .sixteen_cases import CASES
from .snapshot import digest
from .thirteen_oracle import function, observe, split

ROOT = Path(__file__).resolve().parents[2]
EV = ROOT / "docs/evidence/r4-16"
MODEL = agent.models.BASELINES[0]


def tasks():
    return json.loads((EV / "tasks.json").read_bytes())


def strategy():
    names = [
        "history/" + s
        for s in (
            "sixteen",
            "sixteen_cases",
            "fourteen",
            "fourteen_trace",
            "fourteen_search",
            "search_v3",
            "fourteen_model",
            "fourteen_worker",
            "eleven_model",
            "eleven_worker",
            "eleven_patch",
            "ten_patch",
            "thirteen_oracle",
        )
    ]
    names += [
        "workbench/" + s
        for s in (
            "autopilot",
            "coedit",
            "execution_context",
            "linked_agent",
            "call_search",
            "guided",
            "public_trace",
            "local_repository",
            "local_execution",
            "return_edit",
            "anchored",
        )
    ]
    return dict(
        model=asdict(MODEL),
        encoder=linked.call_search.bge.profile(),
        tasks=fingerprint(tasks()),
        policy=digest((EV / "protocol.md").read_bytes()),
        files={
            s: digest((ROOT / "aetheros" / (s + ".py")).read_bytes())
            for s in names + ["testing/backend"]
        },
    )


def admit(roots):
    controls = {}
    for t in tasks():
        case = CASES[t["id"]]
        root = roots[t["repo"]]
        driver = case.driver.replace("ENTRY", t["symbol"])
        a, old = function(root, t)
        b, new = function(root, t, True)
        before = observe(a, driver, case.rows)
        after = observe(b, driver, case.rows)
        public, hidden = split(case, before, after)
        require(all(v[0] == "value" for v in after), "unexpected reference error")
        controls[t["id"]] = dict(
            before=before, after=after, parent=old, fixed=new, public=public, hidden=hidden
        )
    return dict(strategy=strategy(), controls=controls)


def validate(plan):
    entries = tasks()
    prior = [
        x for j in [13, 14, 15] for x in json.loads((EV.parent / f"r4-{j}/tasks.json").read_bytes())
    ]
    require(
        plan["strategy"] == strategy()
        and list(plan["controls"]) == list(CASES) == [t["id"] for t in entries],
        "strategy drift",
    )
    require(
        len({t["fixed"] for t in entries}) == len(entries) == 6
        and len({t["repo"] for t in entries}) >= 2,
        "cohort",
    )
    for t in entries:
        k = t["id"]
        require(
            not any(t["fixed"] == x["fixed"] or t["symbol"] == x["symbol"] for x in prior),
            "reused defect",
        )
        require(
            t["symbol"] not in CASES[k].issue and t["path"] not in CASES[k].issue, "leaked target"
        )
        c = plan["controls"][k]
        require(split(CASES[k], c["before"], c["after"]) == (c["public"], c["hidden"]), "partition")


def public(t, roots, plan):
    case = CASES[t["id"]]
    ctrl = plan["controls"][t["id"]]

    def subset(values):
        return [values[i] for i in ctrl["public"]]

    return Repository.open(str(roots[t["repo"]]) + "::" + t["parent"]), agent.Ticket(
        case.issue, subset(case.rows), subset(ctrl["after"]), subset(ctrl["before"]), case.driver
    )


async def pair(repo, ticket, ask, read, trace, encode):
    location = linked.ctx.locate(repo, ticket, encode, trace)
    audits, candidates = {}, {}
    for arm, chat in (("rules", None), ("agent", ask)):
        audits[arm], candidates[arm] = await linked.solve(repo, ticket, location, chat, trace, read)
    return dict(location=location, arms=audits), candidates


async def run(roots, plan, ledger):
    validate(plan)
    ledger.mkdir()
    client = agent.models.transport(MODEL)
    records = {}
    async with client.session(MODEL.arm) as (complete, session):
        ask = agent.requester(client, MODEL.arm, complete)
        for t in tasks():
            k = t["id"]
            print("Running", k, flush=True)
            stream = []

            def trace(text, driver, rows):
                result = linked.ctx.spectrum(text, driver, rows)
                stream.append(dict(request=fingerprint([text, driver, rows]), result=result))
                return result

            repo, ticket = public(t, roots, plan)
            audit, _ = await pair(
                repo, ticket, ask, agent.engine.read, trace, linked.call_search.bge._run
            )
            records[k] = dict(audit=audit, stream=stream)
            save_new(ledger / (k + ".json"), records[k])
    require(session["removed"] and session["exited"], "unclean session")
    return dict(plan=fingerprint(plan), session=session, records=records)
