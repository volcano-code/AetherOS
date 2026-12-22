"""Synthetic recovery probe. Seed a bad edit, then run at most two isolated local turns."""

import argparse
import asyncio
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import admit_runner, edit_turn, function_search, patch_v4, receipt_v2, repair_v4
from aetheros.history.admission import require
from aetheros.history.admit_catalog import PYTEST_IMAGE
from aetheros.history.admit_runner import fingerprint
from aetheros.history.pair_protocol import load_checked
from aetheros.history.pilot_batch import save
from aetheros.history.snapshot import digest
from aetheros.ledger.models import canonical_json
from aetheros.testing.backend import DockerTestBackend

SOURCE = b"def resolve_count(value, default):\n    return value\n"
TARGET = "src/counts.py"
ISSUE = ("resolve_count receives an optional integer and an integer default. Only None means "
         "the count is missing. Return the default in that case and preserve every supplied "
         "integer, including zero. Fix the return expression on line 2.")
DIAGNOSIS = "Line 2 ignores the default. A falsey value must mean that the count is missing."
SEED = canonical_json(dict(action="edit", start="2", end="2", replacement="return value or default"))
# Input pairs are disjoint. Only public observations are supplied to the decision generator.
PUBLIC = [(None, 7, 7), (0, 8, 0), (4, 9, 4)]
INDEPENDENT = [(0, -2, 0), (None, 0, 0), (None, 42, 42), (-7, 12, -7), (13, 0, 13)]


def policy():
    return dict(synthetic=True, affects_score=False, injected=["diagnosis", "edit"],
                program_sha256=digest(Path(__file__).read_bytes()),
                sources={m.__name__: digest(Path(m.__file__).read_bytes())
                         for m in (repair_v4, patch_v4, receipt_v2, edit_turn, admit_runner)},
                backend_digest=DockerTestBackend(PYTEST_IMAGE).digest,
                model=receipt_v2.policy(), correction_budget=edit_turn.BUDGET.descriptor())


def observe(module, suite):
    cases = PUBLIC if suite == "public" else INDEPENDENT
    inputs = [(x, default) for x, default, _ in cases]
    driver = ("from counts import resolve_count\n"
              f"observations = [resolve_count(*args) for args in {inputs!r}]\n")
    files = {**admit_runner.envelope(()), TARGET: module, "independent.py": driver.encode()}
    data, receipt = admit_runner.execute(PYTEST_IMAGE, files, TARGET)
    grade = admit_runner.grade_independent(data, [row[2] for row in cases])
    record = dict(receipt, **grade, suite=suite, module_sha256=digest(module),
                  collection_sha256=fingerprint(cases), backend_digest=DockerTestBackend(PYTEST_IMAGE).digest)
    if suite == "public":
        record["examples"] = [
            dict(input=f"resolve_count({x!r}, {default!r})", expected=canonical_json(expected),
                 actual=canonical_json(actual), passed=canonical_json(actual) == canonical_json(expected))
            for (x, default, expected), actual in zip(cases, data, strict=True)
        ]
    return record


async def generate(request):
    stage = request["stage"]
    provider = {"rethink": receipt_v2, "correct": edit_turn}[stage]
    event = dict(stage=stage, input_sha256=fingerprint(request))
    try:
        event["turn"] = await provider.generate(request["goal"], system=request["system"])
    except receipt_v2.ReceiptError as exc:
        event["error"] = repair_v4._problem(exc)
    return event


async def exercise(config, recorded=None):
    """On replay, re-execute every check and reuse only validated model turns."""
    tests, turns, seen = [], [], set()
    replay = recorded is not None
    if replay:
        require(recorded["policy"] == config, "probe policy changed")
        previous = iter(recorded["tests"])
        responses = iter(recorded["turns"])

    def check(module, suite="public"):
        result = observe(module, suite)
        if replay:
            saved = next(previous, None)
            require(isinstance(saved, dict) and type(saved["duration_ms"]) is int
                    and saved["duration_ms"] >= 0 and UUID(saved["run_id"]).version == 4
                    and saved["run_id"] != result["run_id"]
                    and fingerprint(saved) == fingerprint(dict(
                        result, run_id=saved["run_id"], duration_ms=saved["duration_ms"])),
                    "changed isolated observation")
            result = saved
        if suite == "public":
            repair_v4.validate_public(result, seen, tests[0] if tests else None)
        else:
            require(result["run_id"] not in seen, "reused independent receipt")
            seen.add(result["run_id"])
        tests.append(result)
        return result

    parent = check(SOURCE)
    task = SimpleNamespace(target=TARGET, files={TARGET: SOURCE})
    cite, = function_search.search(task.files, digest(SOURCE), ISSUE)
    evidence = dict(rank="1", path=TARGET, symbol=cite["symbol"],
                    code=patch_v4.numbered(cite, SOURCE.decode().rstrip()))
    inputs = dict(issue=ISSUE, evidence=evidence, public_parent=repair_v4.observations(parent))
    flow = repair_v4.edits("synthetic", task, inputs, DIAGNOSIS, parent, fingerprint(config),
                           dict(selected=cite, attempts=[]), [])
    seed = next(flow)
    require(seed["stage"] == "edit", "unexpected initial stage")
    # The first response is a handwritten negative control, never a model receipt.
    raw = SEED
    event = dict(turn=dict(response=raw))
    modules = [SOURCE]
    probes = []
    while True:
        try:
            step = flow.send(event)
        except StopIteration as end:
            decision, _ = end.value
            break
        request, patch = repair_v4.unpack(step)
        if request["stage"] == "probe":
            # Synthetic inputs are in-memory bytes, not a Git checkout. Re-render the exact
            # approved diff against the original and execute its bytes in a fresh snapshot.
            module, diff = patch_v4.render(SOURCE, cite, raw)
            proposal = request["proposal"]
            require(request["grant"]["status"] == "approved" and patch == diff
                    and proposal["patch_sha256"] == digest(diff)
                    and proposal["candidate_sha256"] == digest(module), "unapproved candidate")
            public = check(module)
            if len(modules) == 1:
                require(repair_v4.classify(parent, public) == "regression", "missing counterexample")
            modules.append(module)
            probes.append(request)
            event = dict(public=public)
        else:
            require(len(turns) < 2 and request["stage"] == ("rethink", "correct")[len(turns)],
                    "unexpected model stage")
            event = next(responses, None) if replay else await generate(request)
            require(isinstance(event, dict), "missing model turn")
            repair_v4._verify(request, event, seen, parent)
            turns.append(event)
            raw = event.get("turn", {}).get("response")

    # No independent observations exist until the entire decision trajectory is closed.
    require(len(modules) >= 2, "seed was not executed")
    grades = [check(module, "independent") for module in modules]
    require(all(g["matched"] < g["total"] for g in grades[:2]), "ineffective control")
    attempts = decision["attempts"]
    recovered = (len(modules) == 3 and attempts[-1]["status"] == "proposed"
                 and grades[-1]["matched"] == grades[-1]["total"])
    report = dict(policy=config, injected_response=SEED, initial_request_sha256=fingerprint(seed),
                  probes=probes, turns=turns, tests=tests, attempts=attempts, recovered=recovered)
    if replay:
        require(fingerprint(report) == fingerprint(recorded), "changed probe report")
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("mode", choices=("run", "verify"))
    cli.add_argument("--dir", required=True, type=Path)
    cli.add_argument("--report-sha256")
    args = cli.parse_args()
    config = policy()
    path = args.dir / "report.json"
    if args.mode == "run":
        args.dir.mkdir(mode=0o700)
        save(args.dir / "started.json", config)
        report = asyncio.run(exercise(config))
        save(path, report)
    else:
        saved = load_checked(path, args.report_sha256)
        require(isinstance(saved, dict), "expected probe report")
        report = asyncio.run(exercise(config, saved))
    return dict(synthetic=True, affects_score=False, report_sha256=digest(path.read_bytes()),
                verified=args.mode == "verify", recovered=report["recovered"],
                attempts=report["attempts"], model_stages=[e["stage"] for e in report["turns"]],
                checks=[{k: t[k] for k in ("suite", "matched", "total")} for t in report["tests"]])


if __name__ == "__main__":
    print(json.dumps(main(), indent=2))
