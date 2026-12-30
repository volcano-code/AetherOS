"""Seal both arms before opening any independent checks. Count model requests separately."""

import argparse
import asyncio
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import aetheros_intervention_study as study
from scripts.aetheros_semantic_score import (
    read,
    write,
    st,
    blind_score,
    causal_native,
    require,
    same,
    digest,
    fingerprint,
)

EV = study.EV


def policy():
    return {
        Path(m.__file__).name: digest(Path(m.__file__).read_bytes())
        for m in (study, study.agent, study.agent.base)
    }


def seal(folder):
    data = study.score.seal(folder)
    return dict(version=study.agent.VERSION, policy=policy(), scopes=data["scopes"])


def evaluate(roots, proposals):
    results = {}
    for scope, folder in st.POPULATIONS.items():
        answer = read(st.prior.EV / folder / "controls.json")
        for key in st.public(scope)["tickets"]:
            programs = {
                a: proposals[scope, key, a] for a in study.ARMS if (scope, key, a) in proposals
            }
            if not programs:
                continue
            task = answer["tasks"][key]
            ctrl = answer["controls"][key]
            driver = ctrl["driver"].replace("ENTRY", task["symbol"])
            rows = [ctrl["rows"][i] for i in ctrl["hidden"]]
            hidden = {
                a: blind_score.oracle.observe(code, driver, rows)
                for a, (code, _) in programs.items()
            }
            root = roots[task["repo"].split("/")[1]]
            native = causal_native.suites(
                root, task, {a: files for a, (_, files) in programs.items()}
            )
            results[scope + key] = dict(hidden=hidden, native=native)
            print(scope, key, list(programs), flush=True)
    return results


def audit(record, hit, arm):
    rows = record["rows"]
    info = record["info"]
    probes = info.get("probes", [])
    require(
        len(rows) <= int(arm == "model") and len(probes) <= 1 + int(arm == "rules"), "excess budget"
    )
    if not hit:
        same(record, dict(rows=[], info={}, calls=[], diff=None))
        return
    calls = iter(record["calls"])
    same(next(calls)["observed"] is not None or not info["samples"], True)
    attempts = probes + rows
    for index, row in enumerate(attempts):
        if index:
            prior = attempts[index - 1]
            require(prior["executed"] and prior["error"], "continued after success or interruption")
            if row.get("patch"):
                require(row["patch"] != prior["patch"], "repeated patch")
        if row.get("selected"):
            same(next(calls)["observed"], row["observed"])
            same(
                row["executed"],
                study.agent.search.previous._confirmed(row["observed"], len(hit["observations"])),
            )
        else:
            require(not row["executed"] and row["error"], "unexplained missing execution")
        if row["executed"]:
            same(row["feedback"]["outcomes"], fingerprint([v["value"] for v in row["observed"]]))
            same(bool(row["error"]), bool(row["feedback"]["failed"]))
    same(list(calls), [])
    same(
        bool(record["diff"]),
        bool(attempts and attempts[-1]["executed"] and not attempts[-1]["error"]),
    )
    if record["diff"]:
        same(fingerprint(record["diff"]), attempts[-1]["patch"])
    for row in rows:
        turn = row["turn"]
        same(turn["sha256"], fingerprint({k: v for k, v in turn.items() if k != "sha256"}))
        same(turn["model"], st.MODEL.pin)
        same(turn["version"], st.prior.VERSION)
        usage = turn["usage"]
        same(usage["total_tokens"], usage["completion_tokens"] + usage["prompt_tokens"])


def recount(batch, checks):
    same(batch["policy"], policy())
    same(batch["version"], study.agent.VERSION)
    same(list(batch["scopes"]), list(st.POPULATIONS))
    counts = Counter()
    errors = Counter()
    cases = {}
    submitted = set()
    for scope, folder in st.POPULATIONS.items():
        section = batch["scopes"][scope]
        session = section["session"]
        require(
            session["removed"]
            and session["exited"]
            and session["version"] == st.prior.VERSION
            and session["arm"] == st.MODEL.arm,
            "invalid session",
        )
        hits = st.locations(scope)
        same(list(section["tasks"]), list(hits))
        answer = read(st.prior.EV / folder / "controls.json")
        for key, pair in section["tasks"].items():
            name = scope + key
            hit = hits[key]
            same(list(pair), list(study.ARMS))
            for a in study.ARMS:
                audit(pair[a], hit, a)
            model = pair["model"]
            m = model["info"]
            r = pair["rules"]["info"]
            same(m.get("samples"), r.get("samples"))
            same(m.get("probes", []), r.get("probes", [])[:1])
            rows = model["rows"]
            counts.update(
                tasks=1,
                located=int(bool(hit)),
                traced=int(any(m.get("samples", []))),
                interventions=int(bool(m.get("probes"))),
                requests=len(rows),
            )
            for row in rows:
                turn = row["turn"]
                counts.update(
                    executed=int(row["executed"]),
                    tokens=turn["usage"]["total_tokens"],
                    elapsed_ms=turn["elapsed_ms"],
                    after_failed_probe=int(bool(m["probes"])),
                )
                errors[row["error"] or "pass"] += 1
            case = {}
            active = {a for a in study.ARMS if pair[a]["diff"]}
            if active:
                submitted.add(name)
                same(sorted(checks[name]["hidden"]), sorted(active))
            for a in study.ARMS:
                held = False
                native = "no_submission"
                if a in active:
                    task = answer["tasks"][key]
                    ctrl = answer["controls"][key]
                    expected = [ctrl["after"][i] for i in ctrl["hidden"]]
                    held = blind_score.located(task, dict(choice=0, probes=[hit])) and fingerprint(
                        expected
                    ) == fingerprint(checks[name]["hidden"][a])
                    receipt = checks[name]["native"]
                    native = receipt["problem"] or causal_native.native.verdict(
                        receipt["groups"], a
                    )
                written = a == "model" and bool(rows)
                case[a] = dict(
                    public=a in active,
                    held=held,
                    native=native,
                    both=held and native == "passed",
                    origin=("written" if written else "rule") if a in active else None,
                )
                for metric in ("public", "held", "both"):
                    counts[a + "_" + metric] += int(case[a][metric])
                    if written:
                        counts["written_" + metric] += int(case[a][metric])
            for metric in ("held", "both"):
                x, y = [case[a][metric] for a in study.ARMS]
                counts["model_only_" + metric] += int(y and not x)
                counts["rules_only_" + metric] += int(x and not y)
            case["model_request"] = [row["error"] or "pass" for row in rows]
            cases[name] = case
    same(sorted(submitted), sorted(checks))
    return dict(
        batch=fingerprint(batch),
        checks=fingerprint(checks),
        totals=dict(counts),
        errors=dict(errors),
        cases=cases,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("op", choices=["seal", "grade", "verify", "replay"])
    p.add_argument("--roots", type=Path)
    p.add_argument("--folder", type=Path)
    p.add_argument("--execute", action="store_true")
    args = p.parse_args()
    if args.op == "seal":
        write(EV / "batch.json", seal(args.folder))
        return
    archive = read(EV / "batch.json")
    same(archive["policy"], policy())
    if args.op in ("grade", "replay"):
        roots = {p.stem: p for p in args.roots.glob("*.git")}
        proposals = asyncio.run(study.replay(roots, archive, args.execute))
        if args.op == "grade":
            write(EV / "checks.json", evaluate(roots, proposals))
        elif args.execute:
            same(evaluate(roots, proposals), read(EV / "checks.json"))
    report = recount(archive, read(EV / "checks.json"))
    if args.op == "grade":
        write(EV / "report.json", report)
    same(read(EV / "report.json"), report)
    print(report["totals"], report["errors"])


if __name__ == "__main__":
    main()
