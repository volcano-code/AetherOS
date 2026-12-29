#!/usr/bin/env python3
"""Recheck two scripted workbench deliveries on known boltons parents. No model client."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.history import native_score as old  # noqa: E402
from aetheros.history.admission import require  # noqa: E402
from aetheros.history.admit_runner import fingerprint, hashes  # noqa: E402
from aetheros.history.fifteen_score import verify_read  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402
from aetheros.history.snapshot import digest  # noqa: E402
from aetheros.workbench import (  # noqa: E402
    acceptance,
    auto_jobs,
    call_search,
    causal_context,
    causal_jobs,
    delivery_agent,
    delivery_bundle as bundle,
    delivery_receipts as receipts,
    execution_context as context,
    native_partition as native,
)
from aetheros.workbench.local_repository import Repository  # noqa: E402

EV = ROOT / "docs/evidence/r5-03/workbench/modules"
PLAN = "1b4d727d1839a85fc0851caf3b11bda250fb4efbdc8731305becd2491483ee07"
ARCHIVE = {
    "N03": "fe8a6af7e2a7af27073d295337bee6673aa8662d199254aefdc8b007be99c80f",
    "N04": "d472dc998090776b6e2a688b729d6c7653330451741ec89636ce2a4a293d5f21",
}


def registration():
    path = EV / "plan.json"
    same(digest(path.read_bytes()), PLAN)
    plan = bundle.load(path)
    same(list(plan["tasks"]), ["N03", "N04"])
    previous = old.registration()
    same(plan["model"], previous["profile"])
    same(plan["policy"], causal_jobs.context_descriptor())
    for file, checksum in plan["sources"].items():
        same(digest((ROOT / file).read_bytes()), checksum)
    for key, task in plan["tasks"].items():
        prior = previous["tickets"][key]
        same(
            [task["issue"], task["contract"], task["revision"]],
            [prior["issue"], prior["contract"], prior["parent"]],
        )
        old.calibration(prior, bundle.load(old.EV / "native" / key / "contract.json"))
    return plan


def actions(walk):
    job = walk["job"]
    status = job["status"]
    checks = job.get("checks", {})
    require(
        status in ("invalid", "failed", "independent_failed", "verified"), "unfinished inspection"
    )
    sequence = [("causal_context", "review" if checks else "invalid")]
    if status != "invalid":
        sequence.append(("test", "failed" if status == "failed" else "passed"))
    if status in ("verified", "independent_failed"):
        sequence.append(("accept", status))
    same([(r["action"], r["status"]) for r in walk["actions"]], sequence)
    require(
        all(r["binding"] == job["binding"] and r["seconds"] >= 0 for r in walk["actions"]),
        "wrong action target",
    )
    posts = [[name, 200] for name, _ in sequence]
    if status == "verified":
        posts.append(["bundle", 200])
        require(native.SHA.fullmatch(walk["digest"] or ""), "missing bundle")
    else:
        same(walk["digest"], None)
    same(posts, walk["posted"])
    same(walk["errors"], 0)


def usage(attempt, profile):
    summary = attempt["summary"]
    decision = summary["decision"]
    steps, events = summary["steps"], attempt["events"]
    same(decision["policy"], causal_context.VERSION)
    limits = causal_jobs.context_descriptor()
    written = selections = written_runs = selected_runs = 0
    cursor = 0
    for i, step in enumerate(steps):
        stage = "correct" if i else "edit"
        same(step["stage"], stage)
        route = step.get("route")
        picked = step.get("format") == "option"
        require(not route or i > 0, "choice before first draft")
        same(picked, bool(route and route["choice"] != "write"))
        if step["executed"]:
            witness = step["witnesses"]
            require(
                len(witness) == 4
                and all(v in {"fixed", "still"} for v in witness[:2])
                and all(v in {"stable", "broken"} for v in witness[2:]),
                "changed parent",
            )
        else:
            require("witnesses" not in step, "unexecuted example")
        kinds = (["reconsider"] if route else []) + ([] if picked else [stage])
        turns = events[cursor : cursor + len(kinds)]
        same([e["stage"] for e in turns], kinds)
        cursor += len(kinds)
        written += int(not picked)
        selections += int(bool(route))
        if step["executed"]:
            written_runs += int(not picked)
            selected_runs += int(picked)
        for event in turns:
            tokens = event["usage"]
            require(
                event["model"] == profile["pin"]
                and native.SHA.fullmatch(event["request_sha256"])
                and 0 < tokens["completion_tokens"] <= limits["output_tokens"]
                and tokens["prompt_tokens"] > 0
                and tokens["total_tokens"] == tokens["completion_tokens"] + tokens["prompt_tokens"]
                and event["elapsed_ms"] > 0
                and "response" not in event,
                "invalid local event",
            )
        same(step["tokens"], sum(e["usage"]["total_tokens"] for e in turns))
        same(step["elapsed_ms"], sum(e["elapsed_ms"] for e in turns))
    same([len(events), summary["turns"]], [cursor, cursor])
    require(
        len(steps) <= limits["edits"] and selections <= limits["diagnostics"], "budget exceeded"
    )
    same(
        decision["counts"],
        dict(
            diagnostics=selections,
            written=written,
            edits=len(steps),
            model_executions=written_runs,
            rule_executions=selected_runs,
        ),
    )
    for field in ("tokens", "elapsed_ms"):
        same(attempt[field], sum(s[field] for s in steps))
    if decision.get("method"):
        last = steps[-1]
        expected = (
            ["selected", "grammar"] if last.get("format") == "option" else ["written", "model"]
        )
        same([decision["method"], decision["origin"]], expected)
        same(last.get("witnesses"), ["fixed", "fixed", "stable", "stable"])


def probe(spec, binning, task, symbol):
    """Repeat the controlled missing-context check, never the selection decision."""
    ticket = auto_jobs.ticket(task["issue"], json.dumps(task["examples"]))
    for source, expected in (
        (spec, ticket.actual),
        (spec.split("::")[0] + "::" + binning.plan.description["revision"], ticket.expected),
    ):
        repo = Repository.open(source)
        (index,) = [i for i, (cite, *_) in enumerate(repo.index) if cite["symbol"] == symbol]
        hit = context.options(repo, call_search.graph(repo), index)
        text = context.bundle(repo, hit, {})
        driver = ticket.driver(hit["sites"]["A"])
        if source == spec:
            before = context.spectrum(text, driver, ticket.inputs)
            same([item["value"] for item in before], [["error", "NameError"]] * len(ticket.inputs))
        run = causal_context.resolve(repo, text)
        require(run.lines, "missing constants")
        result = run.trace(text, driver, ticket.inputs)
        same([item["value"] for item in result], expected)


def sources(root, task, contract, job, walk, execute):
    spec = str(root) + "::" + task["revision"]
    plan = native.plan_for(spec, contract["plan"]["revision"], contract["plan"]["suite"], [])
    binning = acceptance.Contract(plan, contract)
    repo = Repository.open(spec)
    (attempt,) = job["attempts"]
    proofs = iter(attempt["proofs"])
    seen = set()
    if job.get("sites"):
        for tag in sorted(job["sites"]):
            cite = job["sites"][tag]
            raw = repo.excerpt(cite)
            rest = raw
            parts = []
            while rest:
                n = len(rest.encode()[:1024].decode(errors="ignore"))
                parts.append(next(proofs))
                rest = rest[n:]
            verify_read(cite, raw, parts, seen)
        same(list(proofs), [])
        same(
            causal_jobs._context(repo, job["sites"]).receipt(),
            attempt["summary"]["decision"]["constants"],
        )
    if job["status"] != "invalid":
        same(hashes(causal_jobs.candidate(repo, job)), walk["changed"])
    if execute:
        probe(spec, binning, task, job["citation"]["symbol"])
    return spec


def verify(key, plan, root=None, execute=False):
    task = plan["tasks"][key]
    path = EV / key
    walk = bundle.load(path / "walk.json")
    job = walk["job"]
    (attempt,) = job["attempts"]
    contract = bundle.load(old.EV / "native" / key / "contract.json")
    same(job["contract"], fingerprint(contract))
    require(
        job["module_context"] is True
        and job["retry"] is True
        and job["causal"] is True
        and job["revision"] == task["revision"]
        and job["repo"] == contract["plan"]["repo"]
        and job["model"] == plan["model"]["arm"]
        and job["issue"] == task["issue"]
        and not job.get("parent")
        and job["round"] == 1,
        "wrong task",
    )
    same(json.loads(job["public_examples"]), task["examples"])
    same(delivery_agent._receipt(attempt), attempt["receipt"])
    actions(walk)
    usage(attempt, plan["model"])
    if root:
        spec = sources(root, task, contract, job, walk, execute)
    verified = job["status"] == "verified"
    if job["status"] == "invalid":
        require(
            not job.get("checks") and not attempt["diff"] and not walk["changed"],
            "unexpected delivery",
        )
        same(job["binding"], fingerprint([job["id"], attempt["receipt"]]))
    else:
        same(fingerprint(attempt["diff"]), attempt["summary"]["decision"]["patch"])
        receipts.check_stages(
            contract, job, walk["changed"], job["checks"]["public"]["after"]["source"]
        )
    assets = [walk]
    for filename in ("bundle.json", "replay.json"):
        same((path / filename).is_file(), verified)
    if verified:
        doc, runs = (bundle.load(path / name) for name in ("bundle.json", "replay.json"))
        assets.extend((doc, runs))
        page = walk["digest"]
        record = bundle.check_digest(doc, page)
        same(record["job"], {k: job[k] for k in bundle.RECEIPT_FIELDS})
        same(record["patch"], attempt["diff"])
        same(record["contract"], contract)
        same({k: v["after"] for k, v in record["files"].items()}, walk["changed"])
        decision = attempt["summary"]["decision"]
        model = decision["origin"] == "model"
        proposal = dict(
            policy=decision["policy"],
            origin=decision["origin"],
            round=1,
            parent=None,
            prior_failure=None,
            model=job["model"] if model else None,
            receipt=attempt["receipt"],
            tokens=attempt["tokens"],
            elapsed_ms=attempt["elapsed_ms"],
        )
        if not model:
            proposal["selected_by"] = job["model"]
        same(record["proposal"], proposal)
        before = receipts.audit(doc, runs, page)
        if execute:
            same(receipts.audit(doc, bundle.rehearse(spec, [], doc, page), page), before)
    same(fingerprint(assets), ARCHIVE[key])
    return dict(
        status=job["status"],
        requests=len(attempt["events"]),
        tokens=attempt["tokens"],
        milliseconds=attempt["elapsed_ms"],
        replayed=verified,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, help="existing boltons repository")
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    if args.execute and not args.root:
        parser.error("--execute requires --root")
    plan = registration()
    for key in plan["tasks"]:
        print(key, verify(key, plan, args.root, args.execute), flush=True)


if __name__ == "__main__":
    main()
