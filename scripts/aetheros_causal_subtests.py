#!/usr/bin/env python3
"""Supplemental audit of the R5-03.2 extension receipt rejected for unittest subtests.

Run against the exact same five sources and the same upstream test method.
This program never writes scores or changes the historical native harness.
"""

import argparse
import asyncio
from dataclasses import replace
import importlib.util
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import (  # noqa: E402
    causal_retry_report as report,
    causal_retry_score as score,
    causal_native as native,
)
from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.history.admit_runner import fingerprint, hashes  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402
from aetheros.workbench import native_tests, subtest_events  # noqa: E402

STUDY = report.study
PATH = STUDY.EV / "extension"
KEY = "F16"
OUT = PATH / "subtests.json"
SIDES = ("parent", "reference", *STUDY.MODES)


def adapted():
    # Separate module, launcher and environment digest. Never alter live jobs.
    spec = importlib.util.spec_from_file_location(
        native_tests.__package__ + "._extra_receipt", native_tests.__file__
    )
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    runner.HARNESS += (
        b"\n" + Path(subtest_events.__file__).read_bytes() + b"\nCapture = adapt(Capture)\n"
    )
    return runner


def inputs():
    args = STUDY.inputs("extension")
    old = STUDY.st.read(PATH / "frozen.json")
    score.verify(*args, old)
    rating = STUDY.st.read(PATH / "report.json")
    prior = STUDY.st.read(PATH / "native.json")
    same(fingerprint([old, rating, prior]), report.PUBLISHED["extension"])
    groups = prior["results"][KEY]["groups"]
    (selector,) = groups
    traces = groups[selector]
    same(sorted(traces), sorted(SIDES))
    require(all(r["status"] == "invalid_receipt" for r in traces.values()), "different anomaly")
    return args, old, selector, traces


def inspect(results, traces, selector):
    same(sorted(results), sorted(SIDES))
    for k, r in results.items():
        for f in ("source", "image", "backend"):
            same(r[f], traces[k][f])
        require(
            r["environment"] != traces[k]["environment"]
            and r["status"] == "completed"
            and r["total"] == 17
            and 0 <= r["failed"] <= 17
            and r["skipped"] == 0,
            "expected one test with sixteen explicit subtests",
        )
    for key in ("environment", "image", "backend", "pytest", "suite", "total"):
        require(len({r[key] for r in results.values()}) == 1, "incomparable runs")
    return {arm: native.native.verdict({selector: results}, arm) for arm in STUDY.MODES}


async def run(roots, args, batch, selector, traces, runner):
    _, modules = await score.replay(*args, batch, roots)
    task = STUDY.st.read(STUDY.prior.EV / "extension/controls.json")["tasks"][KEY]
    root = roots[task["repo"].split("/")[-1]]
    specs = [str(root) + "::" + task[k] for k in ("parent", "fixed")]
    parent, ref = map(native.Repository.open, specs)
    registry = native.native_snapshot.Registry(
        {parent.key: specs[0], ref.key: specs[1]}, [parent, ref]
    )
    initial = registry.compare(parent.key, ref.key, selector.partition("::")[0])
    plan = replace(initial, description=dict(initial.description, suite=selector))
    sources = dict(parent=plan.parent, reference=plan.reference)
    for name in STUDY.MODES:
        change = modules[KEY, name]
        same(hashes(change), batch["records"][KEY]["arms"][name]["modules"])
        sources[name] = plan.parent | change
    results = {}
    for k, source in sources.items():
        same(fingerprint(hashes(source)), traces[k]["source"])
        same(native_tests.environment(plan), traces[k]["environment"])
        r = runner.run(plan, source)
        require(r.get("exited") and r.get("cleaned"), "incomplete run")
        results[k] = {
            name: v
            for name, v in r.items()
            if name not in ("run", "exited", "cleaned", "duration_ms")
        }
    return results


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--roots", type=Path, nargs="+", help="rebuild and rerun against these local histories"
    )
    cli.add_argument("--record", action="store_true", help="write once before publication")
    opts = cli.parse_args()
    args, batch, selector, traces = inputs()
    runner = adapted()
    if opts.record and (not opts.roots or OUT.exists()):
        cli.error("a fresh destination and offline roots are required")
    if opts.roots:
        roots = {p.name.removesuffix(".git"): p for p in opts.roots}
        require(len(roots) == len(opts.roots), "duplicate source")
        results = asyncio.run(run(roots, args, batch, selector, traces, runner))
    else:
        results = STUDY.st.read(OUT)["results"]
    grades = inspect(results, traces, selector)
    supplemental = dict(
        key=KEY,
        scope="extension",
        selector=selector,
        scored=False,
        source=fingerprint(traces),
        harness=runner.digest(runner.HARNESS),
        results=results,
        verdicts=grades,
    )
    if opts.record:
        save_new(OUT, supplemental)
    else:
        same(supplemental, STUDY.st.read(OUT))
    print("subtests (supplement only)", grades, fingerprint(supplemental))


if __name__ == "__main__":
    main()
