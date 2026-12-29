#!/usr/bin/env python3
"""Supplementary R5-02.1 vs R5-02.2 comparison. The primary files are read-only."""

import argparse
import asyncio
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import reliable_confirmation as trial  # noqa: E402
from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "command",
        choices=("freeze", "register", "generate", "seal", "grade", "native", "verify", "replay"),
    )
    cli.add_argument("--roots", type=Path, nargs="+")
    cli.add_argument("--prior-roots", type=Path, nargs=8)
    cli.add_argument("--output", type=Path)
    cli.add_argument("--cache", type=Path)
    cli.add_argument("--execute", action="store_true")
    args = cli.parse_args()
    cmd = args.command
    if cmd != "replay" and (args.execute or args.cache or args.prior_roots):
        cli.error("execution, embedding and historical audits require replay")
    if bool(args.output) != (cmd == "generate"):
        cli.error("only generation requires an output directory")
    path = trial.EV
    if cmd == "freeze":
        return save_new(path / "policy.json", trial.policy())
    same(trial.read(path / "policy.json"), trial.policy())
    data = trial.read(path / "public.json")
    if cmd == "register":
        return save_new(path / "plan.json", trial.register(data))
    plan = trial.read(path / "plan.json")
    roots = {p.name.removesuffix(".git"): p for p in args.roots or []}
    if cmd not in ("seal", "verify"):
        require(
            len(roots) == len(args.roots or [])
            and {t["repo"] for t in data["tickets"].values()} <= set(roots),
            "local repositories",
        )
    if cmd == "generate":
        return asyncio.run(trial.generate(data, plan, roots, args.output))

    batch = trial.read(path / "frozen.json")
    trial.validate(data, plan, batch)
    if cmd == "seal":
        print("sealed", len(batch["records"]), trial.fingerprint(batch))
        return
    from aetheros.history import reliable_native as native, reliable_score as score

    if cmd != "verify":
        programs = asyncio.run(
            trial.replay(data, plan, batch, roots, execute=args.execute, cache=args.cache)
        )
    answer = trial.read(path / "controls.json")
    score.controls(data, plan, answer)
    trial.disjoint(answer)
    if cmd != "verify":
        legacy = {p.name.removesuffix(".git"): p for p in args.prior_roots or []}
        require(len(legacy) == len(args.prior_roots or []), "ambiguous legacy sources")
        score.history(answer, roots, legacy, args.execute)
    report = path / "report.json"
    saved = trial.read(report) if cmd != "grade" else None
    obs = (
        score.hidden(programs, answer, batch)
        if cmd == "grade" or args.execute
        else saved["observations"]
    )
    result = trial.summarize(data, plan, batch, answer, obs)
    if cmd == "grade":
        save_new(report, result)
    else:
        same(saved, result)
    for name, t in result["totals"].items():
        print(
            name,
            "executions",
            t["executions"],
            "/",
            t["requests"],
            "public",
            t["public"],
            "independent",
            t["independent"],
            "/",
            t["tasks"],
        )
    print(trial.fingerprint(result))
    if cmd == "grade":
        return
    actual = path / "native.json"
    if cmd == "native" or args.execute:
        require(cmd != "native" or not actual.exists(), "existing native evidence")
        observations = {}
        for key, entry in batch["records"].items():
            if any(v["program"] for v in entry["arms"].values()):
                task = answer["tasks"][key]
                print(key, "checking changed tests", flush=True)
                observations[key] = native.suites(roots[data["tickets"][key]["repo"]], task, entry)
    else:
        observations = trial.read(actual)["results"]
    extra = native.recount(batch, observations, arms=trial.ARMS)
    if cmd == "native":
        save_new(actual, extra)
    else:
        same(trial.read(actual), extra)
    print("native", extra["totals"])


if __name__ == "__main__":
    main()
