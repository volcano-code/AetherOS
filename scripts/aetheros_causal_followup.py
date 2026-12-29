#!/usr/bin/env python3
"""Postmortem of the disclosed B panel. Never regenerate, replace or rescore earlier attempts."""

import argparse
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import causal_native, causal_search_study as trial  # noqa: E402
from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.history.admit_runner import fingerprint, hashes  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402
from aetheros.history.snapshot import digest  # noqa: E402
from aetheros.workbench import causal_investigate as agent, execution_context, grounded_revision  # noqa: E402
from scripts.aetheros_causal_patches import checked_diff  # noqa: E402
from scripts import aetheros_causal_propose as preview  # noqa: E402

SEAL = "8f307f19ee84a52ad38458b5161f994fcd5c2b09b4f2e85cc49a0bdaf7d8a148"
FILE = trial.EV / "followup.json"
ARM = "additional_rules"
prior = trial.prior
score = trial.score.first.prior


def inputs():
    data, plan = trial.inputs()
    batch = trial.read(trial.EV / "frozen.json")
    trial.validate(data, plan, batch)
    same(fingerprint(batch), "961bfdb3cbb258a4f6028d4095681d24fd120a667ad567b29a56d7817720a24e")
    return data, plan, batch


async def check_cases(data, plan, batch, roots, stored=None, execute=False):
    trials, programs, files = {}, {}, {}
    client = prior.long_agent.transport(trial.MODEL)
    for k, entry in batch["records"].items():
        item = data["tickets"][k]
        # Rebuild the submitted draft sequence and original localization before
        # allowing an additional tool. Reuse its public traces and model answers.
        await trial._run(k, item, plan["order"][k], roots, client, None, recorded=entry)
        repo, ticket = prior.base.protocol.inputs(roots, item)
        hit = trial.old.hit(entry)
        original = entry["arms"]["adaptive"]
        if hit is None or original["program"]:
            continue
        old = stored["records"][k] if stored else None
        probe = prior.Witness(
            execution_context.spectrum if execute else None, old["calls"] if old else None
        )
        info, row, proposal = await agent.recover(
            repo,
            grounded_revision.ground(ticket, hit),
            hit,
            original["attempts"],
            None,
            trace=probe,
            mode="rules",
            version=agent.INITIAL,
        )
        arm = dict(attempts=[row] if row else [], program=None, modules=None)
        receipt = dict(
            previous=fingerprint(original),
            location=entry["location"],
            diagnosis=info,
            calls=probe.close(),
            arms={ARM: arm},
            diff=None,
        )
        if proposal:
            code, modules, delta = agent.render(repo, hit["sites"], row, proposal["edits"])
            require(
                code == proposal["code"]
                and modules == proposal["modules"]
                and delta == proposal["diff"],
                "different candidate",
            )
            program = execution_context.bundle(repo, hit, code)
            programs[k, ARM], files[k, ARM] = program, modules
            arm.update(program=digest(program.encode()), modules=hashes(modules))
            receipt["diff"] = checked_diff(repo.files, modules, arm)
        if old is not None:
            same(receipt, dict(old, location=entry["location"]))
        trials[k] = receipt
    return dict(records=trials), programs, files


def summarize(batch, answer, data):
    keys = [
        k
        for k, e in batch["records"].items()
        if trial.old.hit(e) and not e["arms"]["adaptive"]["program"]
    ]
    same(list(data["records"]), keys)
    same(data["based_on"], fingerprint(batch))
    same(data["version"], agent.INITIAL)
    upstream = causal_native.native.recount(data, data["native"], arms=(ARM,))
    submissions = []
    results = {}
    for key, record in data["records"].items():
        entry = batch["records"][key]
        same(record["previous"], fingerprint(entry["arms"]["adaptive"]))
        arm = record["arms"][ARM]
        details = record["diagnosis"]
        attempts = arm["attempts"]
        probes = details["probes"]
        require(
            len(probes) <= agent.probes.LIMIT and len(attempts) <= 1, "additional slot overflow"
        )
        count = len(probes)
        for f in probes:
            require(f["status"] == "measured", "partial probe")
        row = attempts[0] if attempts else None
        if row:
            require(
                row["executed"] is True
                and row["origin"] == "rule"
                and row["turn"] is None
                and row["stage"] == "recover",
                "changed authorship",
            )
            same(row["diagnostic"], fingerprint(details))
            same(row["observed"], record["calls"][-1]["observed"])
            require(all(row["syntax"] != p["syntax"] for p in probes), "diagnostic submitted")
            same(row["status"] == "public_pass", bool(arm["program"]))
        same(len(record["calls"]), count + len(attempts))
        obs = data["observations"].get(key, {}).get(ARM)
        located = score.blind_score.located(answer["tasks"][key], entry["location"])
        verdict = trial.score.first.confirmation.grade_arm(
            arm, located, answer["controls"][key], obs
        )
        if arm["program"]:
            require(row and arm["modules"] and record["diff"], "incomplete proposal")
            same(row["patch"], fingerprint(record["diff"]))
            submissions.append(key)
        else:
            require(record["diff"] is None and arm["modules"] is None, "unsubmitted change")
        hits = 0
        if obs:
            ctrl = answer["controls"][key]
            hits = sum(
                fingerprint(x) == fingerprint(ctrl["after"][i])
                for x, i in zip(obs, ctrl["hidden"], strict=True)
            )
        results[key] = dict(
            probes=count,
            edit=row and row["kind"],
            status=verdict if row else "no_option",
            held=len(obs or []),
            passed=hits,
            upstream=upstream["tasks"][key][ARM],
        )
    same(list(data["observations"]), submissions)
    return results


def number_demo(data, stored, roots=None, execute=False):
    """A second, live copy of the public workflow on the disclosed number parser."""
    folder = trial.EV / "preview/number"
    sample = trial.read(folder / "ticket.json")
    public = data["tickets"]["F09"]
    ticket = preview.parse(sample)
    same(
        [ticket.issue, ticket.inputs, ticket.actual, ticket.expected],
        [public[k] for k in ("issue", "inputs", "actual", "expected")],
    )
    evidence = trial.read(folder / "evidence.json")
    same(fingerprint(evidence), "0be47ffa51ace39a57593797cb06501ab828d38ce90be0804c2d06654c96192b")
    delta = stored["records"]["F09"]["diff"].encode()
    same(digest(delta), evidence["patch"])
    same(evidence["investigation"], stored["records"]["F09"]["diagnosis"])
    same([r["status"] for r in evidence["attempts"]], ["failed", "failed", "failed", "public_pass"])
    if roots:
        # The unified diff is already present in the follow-up receipt.
        with TemporaryDirectory() as output:
            (Path(output) / "evidence.json").write_bytes((folder / "evidence.json").read_bytes())
            (Path(output) / "proposal.patch").write_bytes(delta)
            report = preview.run(
                [
                    "verify",
                    "--source",
                    str(roots["packaging"]) + "::" + public["parent"],
                    "--ticket",
                    str(folder / "ticket.json"),
                    "--output",
                    output,
                    "--digest",
                    fingerprint(evidence),
                    "--explain",
                    *(["--execute"] if execute else []),
                ]
            )
        same(
            [
                report[k]
                for k in ("requests", "tokens", "candidate_executions", "interventions", "origin")
            ],
            [2, 1032, 4, 1, "rule"],
        )
    return preview.explain(evidence)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--roots", nargs="+", type=Path)
    p.add_argument("--execute", action="store_true")
    p.add_argument("--record", action="store_true")
    args = p.parse_args()
    require(not args.execute or args.roots, "missing local histories")
    require(not args.record or args.execute and not FILE.exists(), "need fresh output")
    data, plan, batch = inputs()
    stored = None if args.record else trial.read(FILE)
    if stored is not None:
        same(fingerprint(stored), SEAL)
    if args.roots:
        roots = {p.stem: p for p in args.roots}
        more, programs, modules = asyncio.run(
            check_cases(data, plan, batch, roots, stored, args.execute)
        )
    answer = trial.read(trial.EV / "controls.json")
    trial.controls(data, plan, answer)
    if args.execute:
        outcomes = score.hidden(programs, answer, more)
        native = causal_native.run(roots, answer, more, modules)
        for e in more["records"].values():
            del e["location"]
        fresh = dict(
            version=agent.INITIAL,
            based_on=fingerprint(batch),
            **more,
            observations=outcomes,
            native=native,
        )
        summarize(batch, answer, fresh)
        if args.record:
            save_new(FILE, fresh)
            stored = fresh
        else:
            same(fresh, stored)
    if not args.record:
        number_demo(data, stored, roots if args.roots else None, args.execute)
    print(json.dumps(summarize(batch, answer, stored)))


if __name__ == "__main__":
    main()
