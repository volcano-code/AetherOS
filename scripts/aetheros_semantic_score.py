"""Freeze a complete R5-06 public run, verify model receipts and score it offline."""

import argparse
import asyncio
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import aetheros_semantic as agent
from aetheros.history import causal_study as st, causal_native, blind_score
from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint
from aetheros.history.fourteen_score import same
from aetheros.history.snapshot import digest

EV = st.EV.parent / "r5-06"


def read(path):
    return json.loads(path.read_bytes())


def write(path, data):
    with path.open("x") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))


def seal(folder):
    expected = {s + "-session.json" for s in st.POPULATIONS}
    expected.update(s + k + ".json" for s in st.POPULATIONS for k in st.public(s)["tickets"])
    require({p.name for p in folder.iterdir()} == expected, "incomplete or mixed batch")
    scopes = {}
    for scope in st.POPULATIONS:
        session = read(folder / (scope + "-session.json"))
        require(
            session["removed"] and session["exited"] and session["version"] == st.prior.VERSION,
            "session incomplete",
        )
        scopes[scope] = dict(
            session=session,
            tasks={k: read(folder / (scope + k + ".json")) for k in st.public(scope)["tickets"]},
        )
    return dict(
        version=agent.VERSION, engine=digest(Path(agent.__file__).read_bytes()), scopes=scopes
    )


async def reconstruct(roots, archive, execute):
    same(archive["engine"], digest(Path(agent.__file__).read_bytes()))
    same(archive["version"], agent.VERSION)
    client = st.prior.long_agent.transport(st.MODEL)
    proposals = {}
    for scope in st.POPULATIONS:
        hits = st.locations(scope)
        tasks = archive["scopes"][scope]["tasks"]
        same(list(tasks), list(st.public(scope)["tickets"]))
        for key, item in st.public(scope)["tickets"].items():
            record = tasks[key]
            repo, ticket = st.prior.base.protocol.inputs(roots, item)
            hit = hits[key]
            turns = iter(r["turn"] for r in record["rows"])
            events = iter(
                r["observed"] if r["executed"] else None
                for r in record["rows"]
                if r.get("selected")
            )

            async def ask(prompt):
                turn = next(turns)
                same(turn["version"], st.prior.VERSION)
                return (*client.verify(prompt, turn, st.MODEL.arm), turn)

            def trace(program, driver, inputs):
                obs = next(events)
                if execute:
                    same(agent.ctx.spectrum(program, driver, inputs), obs)
                return obs

            rows, p, points = (
                await agent.solve(repo, ticket, hit, ask, trace) if hit else ([], None, {})
            )
            same(list(turns), [])
            same(list(events), [])
            same(dict(rows=rows, points=points, diff=p["diff"] if p else None), record)
            if p:
                proposals[scope, key] = (agent.ctx.bundle(repo, hit, p["code"]), p["modules"])
    return proposals


def evaluate(roots, proposals):
    report = {}
    for (scope, key), (code, modules) in proposals.items():
        answer = read(st.prior.EV / st.POPULATIONS[scope] / "controls.json")
        task = answer["tasks"][key]
        ctrl = answer["controls"][key]
        driver = ctrl["driver"].replace("ENTRY", task["symbol"])
        hidden = blind_score.oracle.observe(code, driver, [ctrl["rows"][i] for i in ctrl["hidden"]])
        root = roots[task["repo"].split("/")[1]]
        native = causal_native.suites(root, task, {"model": modules})
        report[scope + key] = dict(hidden=hidden, native=native)
        print(scope, key, flush=True)
    return report


def recount(archive, checks):
    same(archive["version"], agent.VERSION)
    same(archive["engine"], digest(Path(agent.__file__).read_bytes()))
    counts = Counter()
    cases = {}
    for scope, folder in st.POPULATIONS.items():
        section = archive["scopes"][scope]
        require(
            section["session"]["exited"]
            and section["session"]["removed"]
            and section["session"]["version"] == st.prior.VERSION
            and section["session"]["arm"] == st.MODEL.arm,
            "incomplete model session",
        )
        answer = read(st.prior.EV / folder / "controls.json")
        old = read(st.EV / "retry" / scope / "report.json")["tasks"]
        hits = st.locations(scope)
        same(list(section["tasks"]), list(hits))
        for key, record in section["tasks"].items():
            name = scope + key
            rows = record["rows"]
            require(len(rows) <= 2 and (not rows or hits[key]), "bad request count")
            if agent.VERSION.endswith(".choice"):
                require(len(rows) <= 1, "choice budget")
                for row in rows:
                    options = row["offered"]
                    require(2 <= len(options) == len(set(options)), "invalid menu")
                    if row["executed"]:
                        require(
                            row["answer"]["pick"] in map(str, range(1, len(options) + 1)),
                            "invalid selection",
                        )
            executed = sum(r["executed"] for r in rows)
            counts.update(
                tasks=1, requests=len(rows), executed=executed, attempted_tasks=int(executed > 0)
            )
            for row in rows:
                turn = row["turn"]
                same(turn["model"], st.MODEL.pin)
                same(turn["sha256"], fingerprint({k: v for k, v in turn.items() if k != "sha256"}))
                usage = turn["usage"]
                same(usage["total_tokens"], usage["completion_tokens"] + usage["prompt_tokens"])
                counts.update(tokens=usage["total_tokens"], elapsed_ms=turn["elapsed_ms"])
                if row["executed"]:
                    require(
                        agent.search.previous._confirmed(
                            row["observed"], len(hits[key]["observations"])
                        ),
                        "incomplete observations",
                    )
                    same(
                        row["feedback"]["outcomes"],
                        fingerprint([v["value"] for v in row["observed"]]),
                    )
                    counts["regression_attempts"] += int(bool(row["feedback"]["regressed"]))
                elif any(
                    reason in ("unchanged", "duplicate_ast") for _, reason in row["rejections"]
                ):
                    counts["requests_blocked_with_repeat_or_noop"] += 1
            submitted = bool(record["diff"])
            same(submitted, name in checks)
            same(submitted, bool(rows and rows[-1]["executed"] and rows[-1]["error"] is None))
            passed = False
            native = "no_submission"
            if submitted:
                same(fingerprint(record["diff"]), rows[-1]["patch"])
                ctrl = answer["controls"][key]
                hit = hits[key]
                located = blind_score.located(answer["tasks"][key], dict(choice=0, probes=[hit]))
                expected = [ctrl["after"][i] for i in ctrl["hidden"]]
                passed = located and fingerprint(checks[name]["hidden"]) == fingerprint(expected)
                receipt = checks[name]["native"]
                native = receipt["problem"] or causal_native.native.verdict(
                    receipt["groups"], "model"
                )
            rules = old[key]["arms"]["rules"]["passed"]
            fallback = not submitted and not any(r["error"] == "incomplete_execution" for r in rows)
            counts.update(
                projected_with_old_rules=int(passed or (fallback and rules)),
                public=int(submitted),
                held=int(passed),
                both=int(passed and native == "passed"),
                rules=int(rules),
                model_only=int(passed and not rules),
                rules_only=int(rules and not passed),
                recovered=int(passed and executed > 1),
            )
            cases[name] = dict(
                requests=len(rows),
                executed=executed,
                errors=[r["error"] for r in rows],
                public=submitted,
                held=passed,
                upstream=native,
                old_rules=rules,
            )
    require(set(checks) == {k for k, v in cases.items() if v["public"]}, "extra results")
    return dict(
        batch=fingerprint(archive), checks=fingerprint(checks), totals=dict(counts), cases=cases
    )


def main():
    global agent, EV
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("op", choices=["seal", "score", "verify", "replay"])
    parser.add_argument("--folder", type=Path)
    parser.add_argument("--roots", type=Path)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--choice", action="store_true")
    args = parser.parse_args()
    if args.choice:
        from scripts import aetheros_semantic_choice as agent

        EV = EV / "choice"
        if args.op == "seal":
            EV.mkdir(exist_ok=True)
    if args.op == "seal":
        require(args.folder is not None, "provide --folder")
        write(EV / "batch.json", seal(args.folder))
        return
    archive = read(EV / "batch.json")
    if args.op in ("score", "replay"):
        require(args.roots is not None, "provide --roots")
        roots = {p.stem: p for p in args.roots.glob("*.git")}
        proposals = asyncio.run(reconstruct(roots, archive, args.execute))
        if args.op == "score":
            write(EV / "checks.json", evaluate(roots, proposals))
        if args.op == "replay" and args.execute:
            same(evaluate(roots, proposals), read(EV / "checks.json"))
    report = recount(archive, read(EV / "checks.json"))
    if args.op == "score":
        write(EV / "report.json", report)
    else:
        same(report, read(EV / "report.json"))
    print(report["totals"])


if __name__ == "__main__":
    main()
