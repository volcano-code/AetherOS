#!/usr/bin/env python3
"""Score sealed, unadapted CLI proposals on imported Python packages, offline."""

import argparse
import asyncio
from collections import Counter
from dataclasses import replace
import json
from pathlib import Path
import re
import sys
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aetheros.history import causal_native, causal_score  # noqa: E402
from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.history.admit_runner import fingerprint, hashes  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402
from aetheros.history.nineteen_pool import Exclusions  # noqa: E402
from aetheros.history.snapshot import digest  # noqa: E402
from scripts import aetheros_causal_contract as service, aetheros_causal_direct as trial  # noqa: E402
from scripts.aetheros_causal_replay import operand_format  # noqa: E402

EV, read, prior, preview = trial.EV, trial.read, trial.prior, trial.preview
MODES = trial.MODES
scorer = trial.panel.score.first.prior
native = causal_native.native
SEALED = "8b2c1b00e53fb0489a2a58a6587e927069d2da510c8f2936f14bd6b842e4b794"


def sealed():
    data, plan = trial.inputs()
    path = EV / "frozen.json"
    same(digest(path.read_bytes()), SEALED)
    batch = read(path)
    trial.validate(plan, batch)
    return data, plan, batch


def labels(data, plan, answer):
    trial.panel.controls(data, plan, answer)
    seen = Exclusions()
    previous = read(trial.panel.EV / "controls.json")
    same(fingerprint(previous), read(trial.panel.EV / "public.json")["commitment"])
    for task in previous["tasks"].values():
        seen.remember(task)
    same(list(answer["admission"]), plan["tasks"])
    for k, t in answer["tasks"].items():
        ctrl = answer["controls"][k]
        require(not seen.overlaps(t), "previous repair")
        seen.remember(t)
        item = data["tickets"][k]
        require(
            not re.search(r"\b" + re.escape(t["symbol"]) + r"\b", item["issue"], re.I),
            "symbol in ticket",
        )
        # Distinguish equal JSON objects with different insertion order.
        same(json.dumps(item["inputs"]), json.dumps(ctrl["rows"][:4]))
        service.verify(t, ctrl, answer["admission"][k])


def check_slot(key, mode, ticket, slot):
    evidence = slot["evidence"]
    summary = slot["summary"]
    raw = read(trial.ticket_path(key))
    same(
        evidence["binding"],
        dict(
            format=preview.FORMAT,
            search=preview.causal_search.VERSION,
            context=preview.causal_context.VERSION,
            repo=fingerprint([ticket["repo"], ticket["parent"]]),
            revision=ticket["parent"],
            ticket=fingerprint(raw),
            mode=mode,
            model=preview.MODEL.pin if mode == "adaptive" else None,
            investigation=preview.causal_investigate.VERSION,
            refinement=preview.causal_refine.VERSION,
        ),
    )
    same(summary["revision"], ticket["parent"])
    same(evidence["encoder"]["query"], digest(ticket["issue"].encode()))
    same(evidence["encoder"]["profile"], fingerprint(prior.vector_index.profile()))
    hit = trial.panel.base.old.chosen(evidence["location"])
    if hit:
        same([o["value"] for o in hit["observations"]], ticket["actual"])
    rows = evidence["attempts"]
    turns = [r["turn"] for r in rows if r["turn"] is not None]
    require(not turns or (mode == "adaptive" and hit), "inference without location")
    for turn in turns:
        causal_score._receipt(turn)
    session = evidence["session"]
    if mode == "adaptive" and hit:
        require(
            session["exited"] is True
            and session["removed"] is True
            and session["arm"] == preview.MODEL.arm
            and session["version"] == prior.VERSION
            and causal_score._sha(session["session_sha256"]),
            "model session incomplete",
        )
    else:
        same(session, None)
    probes = evidence.get("investigation", {}).get("probes", [])
    counts = Counter(r["stage"] for r in rows)
    require(
        len(turns) <= 4
        and counts["recover"] <= 1
        and counts["refine"] <= 1
        and len(rows) - counts["refine"] - counts["recover"] <= 3
        and len(probes) <= 2
        and (not rows or hit),
        "attempt budget",
    )
    accepted = [i for i, r in enumerate(rows) if r["status"] == "public_pass"]
    if slot["patch"]:
        same(accepted, [len(rows) - 1])
        same(rows[-1]["patch"], fingerprint(slot["patch"]))
        require(rows[-1]["executed"] and evidence["status"] == "review", "unexecuted submission")
        same([o["value"] for o in rows[-1]["observed"]], ticket["expected"])
    else:
        require(not accepted and evidence["status"] != "review", "lost proposal")
    same(
        summary,
        dict(
            status="ambiguous" if evidence["location"].get("ambiguous") else evidence["status"],
            mode=mode,
            digest=fingerprint(evidence),
            revision=ticket["parent"],
            origin=rows[-1]["origin"] if slot["patch"] else None,
            attempts=len(rows),
            probes=len(evidence["search_calls"]),
            locations_considered=len(evidence["location"]["probes"]),
            executions=len(evidence["calls"]),
            requests=len(turns),
            tokens=sum(t["usage"]["total_tokens"] for t in turns),
            public_examples=len(ticket["inputs"]),
            patch=evidence["patch"],
            linked=any(r["stage"] == "linked" for r in rows),
            elapsed_ms=sum(t["elapsed_ms"] for t in turns),
            errors=[r["error"] for r in rows if r["error"]],
            verification="generated",
            interventions=len(probes),
            candidate_executions=sum(r["executed"] for r in rows),
            recovery_attempted=bool(counts["recover"]),
            refinement=rows[-1]["kind"] if rows and rows[-1]["stage"] == "refine" else None,
        ),
    )


def reconstruct(data, batch, roots, execute, cache):
    modules = {}
    vectors = prior.vector_index.VectorIndex(path=cache) if cache else None
    for key, item in data["tickets"].items():
        repo, ticket = prior.base.protocol.inputs(roots, item)
        for mode, slot in batch["records"][key]["arms"].items():
            if "error" in slot:
                continue
            check_slot(key, mode, item, slot)
            evidence = slot["evidence"]
            if vectors:
                fresh = vectors.score(repo, ticket.issue)
                for field in ("profile", "documents", "query", "cosines"):
                    same(evidence["encoder"][field], fresh[field])
            with operand_format():
                result, diff, delta = asyncio.run(
                    preview.preview(
                        repo, ticket, evidence["binding"], recorded=evidence, execute=execute
                    )
                )
            same(result, evidence)
            same(diff.decode(), slot["patch"] or "")
            require(bool(delta) == bool(diff), "missing file reconstruction")
            if delta:
                modules[key, mode] = delta
        print(key, "replayed", flush=True)
    return modules


def changes(batch, answer, modules, roots):
    """Retain both file hashes and source-tree hashes for independent import checks."""
    packages, upstream, submitted = {}, {}, {}
    for key, entry in batch["records"].items():
        task = answer["tasks"][key]
        ctrl = answer["controls"][key]
        root = roots[task["repo"].split("/")[1]]
        files = {m: modules[key, m] for m in MODES if (key, m) in modules}
        submitted[key] = {m: hashes(v) for m, v in files.items()}
        valid = {
            m: delta
            for m, delta in files.items()
            if scorer.blind_score.located(task, entry["arms"][m]["evidence"]["location"])
        }
        packages[key] = service.execute(root, task, ctrl, valid)
        if files:
            upstream[key] = changed_tests(root, task, files)
        print(key, "package checked", flush=True)
    return dict(packages=packages, submitted=submitted, upstream=upstream)


def changed_tests(root, task, patches):
    """Use every changed upstream selector with the same local dependencies as the import check."""
    specs = [str(root) + "::" + task[k] for k in ("parent", "fixed")]
    base, ref = map(preview.Repository.open, specs)
    registry = service.native_snapshot.Registry(
        {base.key: specs[0], ref.key: specs[1]}, [base, ref]
    )
    deps = service.dependencies(base.files[task["path"]])
    try:
        plans = {}
        for target in native.changed(base.files, ref.files):
            plan = registry.compare(base.key, ref.key, target.partition("::")[0])
            desc = dict(plan.description, suite=target)
            if deps:
                require(
                    not any(p.startswith("distutils/") for p in plan.parent | plan.reference),
                    "shadow",
                )
                desc.update(
                    dependencies=[service.DISTRIBUTION], dependency_digest=fingerprint(hashes(deps))
                )
            plans[target] = replace(plan, description=desc, deps=deps)
    except (SyntaxError, ValueError, RecursionError):
        return dict(problem="unsupported_snapshot", groups={})
    groups = {}
    for target, plan in plans.items():
        require(
            all(v and v.keys() <= plan.parent.keys() for v in patches.values()), "non-source change"
        )
        versions = dict(parent=plan.parent, reference=plan.reference)
        versions.update({k: plan.parent | v for k, v in patches.items()})
        groups[target] = {k: native._probe(plan, v) for k, v in versions.items()}
    return dict(problem=None, groups=groups)


def compare_runs(actual, prior_results):
    """Run ids and durations are checked by verify_receipt and may differ between runs."""

    def stable(raw):
        return dict(
            raw,
            packages={
                k: dict(
                    pkg,
                    runs={
                        label: {a: b for a, b in row.items() if a not in ("run", "duration_ms")}
                        for label, row in pkg["runs"].items()
                    },
                )
                for k, pkg in raw["packages"].items()
            },
        )

    same(stable(actual), stable(prior_results))


def classify(slot, located, failed):
    if "error" in slot:
        return dict(status="interrupted", error=slot["error"], located=False, submitted=False)
    evidence = slot["evidence"]
    submitted = bool(slot["patch"])
    rows = evidence["attempts"]
    result = slot["summary"]
    if not located:
        status = (
            "wrong_location" if evidence["location"]["choice"] is not None else result["status"]
        )
    elif not submitted:
        status = result["status"]
    elif failed:
        status = "public_mismatch" if min(failed) < 4 else "held_failure"
    else:
        require(failed == [], "missing package results")
        status = "passed"
    success = status == "passed"
    return dict(
        status=status,
        located=located,
        submitted=submitted,
        failed=failed,
        origin=result["origin"],
        refinement=result["refinement"],
        recovered=success and any(r["executed"] and r["status"] == "failed" for r in rows[:-1]),
        attempted=len(rows),
        executed=result["candidate_executions"],
        interventions=result["interventions"],
        written_executed=sum(r["executed"] and r["origin"] == "written" for r in rows),
        requests=result["requests"],
        tokens=result["tokens"],
        elapsed_ms=result["elapsed_ms"],
        errors=result["errors"],
    )


def totals(rows):
    passed = [r for r in rows if r["status"] == "passed"]
    return dict(
        tasks=len(rows),
        located=sum(r["located"] for r in rows),
        attempted=sum(bool(r.get("attempted")) for r in rows),
        executed=sum(bool(r.get("executed")) for r in rows),
        submitted=sum(r["submitted"] for r in rows),
        passed=len(passed),
        written=sum(r["origin"] == "written" for r in passed),
        rule=sum(r["origin"] == "rule" for r in passed),
        recovered=sum(r["recovered"] for r in passed),
        via_refinement=sum(r["refinement"] is not None for r in passed),
        interrupted=sum(r["status"] == "interrupted" for r in rows),
        measured={
            k: sum(r[k] for r in rows if k in r)
            for k in (
                "attempted",
                "executed",
                "interventions",
                "requests",
                "written_executed",
                "tokens",
                "elapsed_ms",
            )
        },
    )


def report(data, plan, batch, answer, raw):
    trial.validate(plan, batch)
    labels(data, plan, answer)
    same(list(raw["packages"]), plan["tasks"])
    same(list(raw["submitted"]), plan["tasks"])
    tasks, records = {}, {}
    ids = set()
    for key, entry in batch["records"].items():
        task = answer["tasks"][key]
        ctrl = answer["controls"][key]
        item = data["tickets"][key]
        arms = entry["arms"]
        modules = raw["submitted"][key]
        same(list(modules), [m for m in MODES if arms[m].get("patch")])
        location = {}
        native_arms = {}
        for mode in MODES:
            slot = arms[mode]
            if "error" not in slot:
                check_slot(key, mode, item, slot)
                location[mode] = scorer.blind_score.located(task, slot["evidence"]["location"])
            if mode in modules:
                require(
                    modules[mode] and all(causal_score._sha(v) for v in modules[mode].values()),
                    "invalid submitted file",
                )
            native_arms[mode] = dict(
                program=slot.get("summary", {}).get("patch"), modules=modules.get(mode)
            )
        records[key] = dict(arms=native_arms)
        eligible = [m for m in modules if location[m]]
        package = raw["packages"][key]
        admission = answer["admission"][key]
        same(package["plan"], admission["plan"])
        failures = service.verify(task, ctrl, package, eligible)
        for run in [*admission["runs"].values(), *package["runs"].values()]:
            require(run["run"] not in ids, "reused package run")
            ids.add(run["run"])
        for m in eligible:
            same(list(modules[m]), [task["path"]])
            require(package["sources"][m] != package["sources"]["parent"], "unchanged package")
        tasks[key] = dict(
            repo=task["repo"],
            symbol=task["symbol"],
            inputs=len(ctrl["rows"]),
            arms={m: classify(arms[m], location.get(m, False), failures.get(m)) for m in MODES},
        )
    upstream = native.recount(dict(records=records), raw["upstream"], arms=MODES)
    scores = {m: totals([r["arms"][m] for r in tasks.values()]) for m in MODES}
    wins = {m: {k for k, v in tasks.items() if v["arms"][m]["status"] == "passed"} for m in MODES}
    return dict(
        seal=batch["seal"],
        controls=data["commitment"],
        receipts=fingerprint(raw),
        tasks=tasks,
        totals=scores,
        upstream=dict(tasks=upstream["tasks"], totals=upstream["totals"]),
        adaptive_only=sorted(wins["adaptive"] - wins["rules"]),
        rules_only=sorted(wins["rules"] - wins["adaptive"]),
    )


def audit(args):
    data, plan, batch = sealed()
    live = args.command == "grade"
    history = args.command != "verify"
    if history:
        roots = {p.stem: p for p in args.roots}
        legacy = {p.name: p for p in args.legacy or []}
        require(
            len(roots) == len(args.roots)
            and {t["repo"] for t in data["tickets"].values()} <= set(roots),
            "incomplete local histories",
        )
        modules = reconstruct(data, batch, roots, args.execute, args.vectors)
    # Never expose the held-out calls to the preview. Only score after reconstructing every slot.
    answer = read(args.answers if live else EV / "controls.json")
    labels(data, plan, answer)
    if history:
        require(legacy or not (live or args.execute), "prior worktrees required")
        scorer.history(answer, roots, legacy, execute=args.execute)
    if live or (history and args.execute):
        raw = changes(batch, answer, modules, roots)
        result = report(data, plan, batch, answer, raw)
    if live:
        for key, obj in (("controls", answer), ("receipts", raw), ("report", result)):
            save_new(EV / (key + ".json"), obj)
    else:
        saved = read(EV / "receipts.json")
        if history:
            for key, files in saved["submitted"].items():
                same(files, {m: hashes(modules[key, m]) for m in MODES if (key, m) in modules})
            if args.execute:
                compare_runs(raw, saved)
        result = report(data, plan, batch, answer, saved)
        same(result, read(EV / "report.json"))
    print(json.dumps(result["totals"], ensure_ascii=False))
    print("upstream", result["upstream"]["totals"])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    cmd = p.add_subparsers(dest="command", required=True)
    cmd.add_parser("verify", help="check the archived evidence, no model or checkout needed")
    grade = cmd.add_parser("grade", help="first scoring only, after sealing")
    grade.add_argument("--answers", type=Path, required=True)
    replay = cmd.add_parser("replay", help="reconstruct both paths using recorded inference")
    for action in (grade, replay):
        action.add_argument("--roots", type=Path, nargs="+", required=True)
        action.add_argument("--legacy", type=Path, nargs="+", required=action is grade)
        action.add_argument(
            "--execute", action="store_true", help="repeat code execution on local snapshots"
        )
        action.add_argument(
            "--vectors", type=Path, help="also calibrate retrieval using this private cache"
        )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        audit(p.parse_args())


if __name__ == "__main__":
    main()
