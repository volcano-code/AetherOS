#!/usr/bin/env python3
"""Retrospective ablation on all ten *disclosed* panel C tasks.

No sampling, location requests or inference. Replay the exact panel first.
Keep the review and grading separate from the independent study.
"""

import argparse
import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import causal_transfer as panel, causal_native as native  # noqa: E402
from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.history.admit_runner import fingerprint, hashes  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402
from aetheros.history.snapshot import digest  # noqa: E402
from aetheros.workbench import causal_refine as review, execution_context, reliable_agent  # noqa: E402
from scripts.aetheros_causal_replay import operand_format  # noqa: E402

ROOT = panel.EV / "review"
PUBLIC = ROOT / "extra.json"
CHECKS = ROOT / "checks.json"
PANEL = "53e02d09897ad753573e740913d18be5bb472bc30146229ff5814aa80e6e9bd5"
LABELS = "cd42094e675ad18733670271eecd9b61d431be1065fe62184dcd2228a204b586"
ARMS = ("adaptive_plus", "rules_plus")
SCORER = panel.score.first.prior
SEAL = "41e166f8c440d8ea9fe12abc69161cdb42e9de5976137240679920763f598a03"


def source():
    data, plan = panel.inputs()
    batch = panel.read(panel.EV / "frozen.json")
    same(fingerprint(batch), PANEL)
    previous = panel.validate(data, plan, batch)["records"]
    require(
        len(previous) == 10
        and all(not e["arms"][a]["program"] for e in previous.values() for a in ARMS),
        "expected exactly the ten non-submissions from panel C",
    )
    return data, plan, batch, previous


def reconstruct(roots, *, recorded=None, execute=False):
    data, plan, batch, previous = source()
    with operand_format():
        programs, modules = asyncio.run(panel.replay(data, plan, batch, roots))
    require(not programs and not modules, "unexpected submission")
    records = {}
    for key, entry in previous.items():
        hit = panel.base.old.hit(entry)
        repo, ticket = panel.prior.base.protocol.inputs(roots, data["tickets"][key])
        public = panel.grounded_revision.ground(ticket, hit) if hit else None
        arms = {}
        for name in ARMS:
            original = entry["arms"][name]
            witness = panel.prior.Witness(
                execution_context.spectrum if execute or recorded is None else None,
                recorded["records"][key][name]["calls"] if recorded else None,
            )
            row = patch = None
            if hit:
                row, patch = review.revise(
                    repo,
                    public,
                    hit,
                    original["attempts"],
                    entry["extra"][name]["diagnosis"],
                    trace=witness,
                )
            item = dict(
                prefix=fingerprint(original),
                calls=witness.close(),
                row=row,
                program=None,
                modules=None,
            )
            if patch:
                code, files, diff = review.render(repo, hit["sites"], row, patch["edits"])
                same(
                    [code, hashes(files), diff],
                    [patch["code"], hashes(patch["modules"]), patch["diff"]],
                )
                program = execution_context.bundle(repo, hit, code)
                same([fingerprint(program), fingerprint(diff)], [row["program"], row["patch"]])
                programs[key, name], modules[key, name] = program, files
                item.update(program=digest(program.encode()), modules=hashes(files))
            arms[name] = item
        records[key] = arms
    result = dict(version=review.VERSION, cohort="disclosed", parent=PANEL, records=records)
    if recorded is not None:
        same(result, recorded)
    return result, programs, modules


def validate(data, previous, ledger):
    same(
        [ledger["version"], ledger["cohort"], ledger["parent"]],
        [review.VERSION, "disclosed", PANEL],
    )
    same(list(previous), list(ledger["records"]))
    records = {}
    for k, item in ledger["records"].items():
        entry = previous[k]
        hit = panel.base.old.hit(entry)
        ticket = data["tickets"][k]
        same(list(item), list(ARMS))
        arms = {}
        for name, extra in item.items():
            original = entry["arms"][name]
            same(extra["prefix"], fingerprint(original))
            row = extra["row"]
            calls = extra["calls"]
            attempts = original["attempts"]
            same(len(calls), int(bool(row)))
            if row:
                require(
                    hit
                    and row["stage"] == "refine"
                    and row["turn"] is None
                    and all(
                        a["status"] in {"failed", "rejected"} and a.get("syntax") != row["syntax"]
                        for a in attempts
                    ),
                    "invalid additional attempt",
                )
                for field in ("syntax", "program", "patch"):
                    require(panel.score.first._sha(row[field]), "missing review digest")
                require(panel.score.first._sha(calls[0]["request"]), "incomplete witness")
                kind = row["kind"]
                require(
                    kind in {"index_type", "normal_assignment", "boundary"}, "unregistered review"
                )
                same(row["origin"], "written" if kind == "normal_assignment" else "rule")
                if kind != "index_type":
                    step = row["basis"]["step"]
                    require(
                        name == "adaptive_plus" and 1 <= step <= len(attempts),
                        "model attribution without an original answer",
                    )
                    before = attempts[step - 1]
                    require(before["turn"] and before["origin"] == "written", "missing model reply")
                    same(
                        row["at"],
                        next(
                            (
                                a["at"]
                                for a in before["candidates"]
                                if a["role"] == row["basis"]["role"]
                            ),
                            None,
                        ),
                    )
                    if kind == "normal_assignment":
                        require(
                            before["status"] == "rejected"
                            and any(
                                c["role"] == row["basis"]["role"] and c["error"] == "unbound_local"
                                for c in before["candidates"]
                            ),
                            "missing original refusal",
                        )
                    else:
                        require(
                            before["executed"]
                            and before["selected"] == row["basis"]["role"]
                            and before["feedback"]["repaired"]
                            and not before["feedback"]["regressed"],
                            "not a partial repair",
                        )
                result = calls[0]["observed"]
                parent = hit["observations"]
                complete = reliable_agent._confirmed(result, len(parent))
                same(row["executed"], complete)
                if complete:
                    reason, facts = reliable_agent._diagnose(
                        SimpleNamespace(**ticket), parent, result, attempts
                    )
                    same(
                        [row["observed"], row["error"], row["feedback"], row["status"]],
                        [result, reason, facts, "failed" if reason else "public_pass"],
                    )
                else:
                    same(row["status"], "inconclusive")
            if row and row["status"] == "public_pass":
                require(
                    panel.score.first._sha(extra["program"])
                    and extra["modules"]
                    and all(panel.score.first._sha(x) for x in extra["modules"].values()),
                    "missing program",
                )
            else:
                same([extra["program"], extra["modules"]], [None, None])
            arms[name] = dict(
                attempts=attempts + ([row] if row else []),
                program=extra["program"],
                modules=extra["modules"],
            )
        records[k] = dict(location=entry["location"], arms=arms)
    return dict(records=records)


def answers():
    data, plan = panel.inputs()
    labels = panel.read(panel.EV / "controls.json")
    same(fingerprint(labels), LABELS)
    panel.controls(data, plan, labels)
    return labels


def score(ledger, group, labels, observed, results):
    outcomes = native.native.recount(group, results, arms=ARMS)
    receipt = {}
    tasks = {}
    for k, trial in group["records"].items():
        located = SCORER.blind_score.located(labels["tasks"][k], trial["location"])
        tasks[k] = {}
        for n, arm in trial["arms"].items():
            row = ledger["records"][k][n]["row"]
            actual = observed.get(k, {}).get(n)
            status = panel.score.first.confirmation.grade_arm(
                arm, located, labels["controls"][k], actual
            )
            if actual is not None:
                receipt.setdefault(k, {})[n] = actual
            tasks[k][n] = dict(
                public=bool(arm["program"]),
                passed=status == "passed",
                upstream=outcomes["tasks"][k][n],
                kind=row and row["kind"],
                executed=bool(row and row["executed"]),
                after_failure=bool(
                    status == "passed"
                    and any(a["executed"] and a["status"] == "failed" for a in arm["attempts"][:-1])
                ),
            )
    same(receipt, observed)
    totals = {}
    for name in ARMS:
        counts = [v[name] for v in tasks.values()]
        totals[name] = dict(
            tasks=len(counts),
            additional=sum(x["kind"] is not None for x in counts),
            upstream=sum(x["upstream"] == "passed" for x in counts),
            **{
                field: sum(x[field] for x in counts)
                for field in ("executed", "public", "passed", "after_failure")
            },
        )
    return dict(
        seal=fingerprint(ledger), observations=observed, native=outcomes, tasks=tasks, totals=totals
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", choices=("record", "grade", "verify", "replay"))
    cli.add_argument("--roots", nargs="+", type=Path, default=[])
    cli.add_argument("--execute", action="store_true")
    args = cli.parse_args()
    data, _, _, previous = source()
    roots = {r.stem: r for r in args.roots}
    if args.command != "verify":
        require(
            len(roots) == len(args.roots)
            and {t["repo"] for t in data["tickets"].values()} <= set(roots),
            "local panel C repositories required",
        )
    require(not args.execute or args.command == "replay", "--execute requires replay")
    if args.command == "record":
        require(not PUBLIC.exists() and not CHECKS.exists(), "already recorded")
        ledger, _, _ = reconstruct(roots)
        validate(data, previous, ledger)
        ROOT.mkdir(exist_ok=True)
        save_new(PUBLIC, ledger)
        print("sealed public review", fingerprint(ledger))
        return
    ledger = panel.read(PUBLIC)
    group = validate(data, previous, ledger)
    grading = args.command == "grade"
    if args.command != "verify":
        _, programs, files = reconstruct(roots, recorded=ledger, execute=args.execute)
    labels = answers()
    if grading:
        require(not CHECKS.exists(), "already graded")
    else:
        saved = panel.read(CHECKS)
        same(fingerprint([ledger, saved]), SEAL)
    if grading or args.execute:
        observed = SCORER.hidden(programs, labels, group)
        upstream = native.run(roots, labels, group, files)
    else:
        observed = saved["observations"]
        upstream = saved["native"]["results"]
    report = score(ledger, group, labels, observed, upstream)
    if grading:
        save_new(CHECKS, report)
        print("disclosed review digest", fingerprint([ledger, report]))
    else:
        same(saved, report)
    print("known panel C only", report["totals"])


if __name__ == "__main__":
    main()
