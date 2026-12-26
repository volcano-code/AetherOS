"""R4-19. Default verification uses only versioned evidence. No network clients or downloads."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aetheros.history import eighteen, nineteen
from aetheros.history import nineteen_audit as ledger
from aetheros.history import nineteen_pool as pool
from aetheros.history.admission import require, save_new
from aetheros.history.admit_runner import fingerprint
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.workbench import auto_jobs, decision_events
from aetheros.workbench.local_repository import Repository
from scripts import aetheros_eighteen as historical

EV = eighteen.EV.parent / "r4-19"


def load(path):
    return parse_protocol_json(path.read_bytes())


def evaluate(repo, ticket_file, output, *, solver=None):
    """Run a user-supplied public JSON ticket, never a reserve ID or a grading adapter."""
    require(not output.exists(), "choose a new output file")
    data = load(ticket_file)
    require(type(data) is dict and set(data) == {"issue", "examples"}, "public ticket required")
    issue = auto_jobs.issue_text(data["issue"])
    ticket = auto_jobs.ticket(issue, json.dumps(data["examples"], allow_nan=False))
    audit, _ = asyncio.run(nineteen.evaluate(repo, ticket, eighteen.MODEL, solver=solver))
    result = dict(
        scope="public_only",
        revision=repo.revision,
        model=eighteen.MODEL.pin,
        events={k: a["events"] for k, a in audit["arms"].items()},
        arms={k: a["decision"] for k, a in audit["arms"].items()},
    )
    save_new(output, result)
    return result


def compare_smoke(job, report):
    ledger.check_smoke(job)
    decisions, events = report["arms"], report["events"]
    require(
        report["scope"] == "public_only"
        and report["revision"] == job["revision"]
        and report["model"] == eighteen.MODEL.pin
        and set(decisions) == set(events) == set(ledger.ARMS)
        and fingerprint(decisions["agent"])
        == fingerprint(job["attempts"][0]["summary"]["decision"]),
        "unpaired workbench smoke",
    )
    for arm, decision in decisions.items():
        rows = events[arm]
        require(
            decision["policy"] == job["policy"]
            and decision["input_sha256"] == decisions["agent"]["input_sha256"]
            and fingerprint(decision_events.counts(rows)) == fingerprint(decision["counts"])
            and (arm == "agent" or all(e["origin"] == "grammar" for e in rows)),
            "changed synthetic control",
        )
    agent = events["agent"]
    require(
        decisions["rules"]["location_sha256"] == decisions["agent"]["location_sha256"]
        and [e["stage"] for e in agent] == ["diagnose", "edit"]
        and agent[1]["patch"] == decisions["agent"]["patch"]
        and not any(e["error"] for e in agent)
        and len({e["receipt"] for e in agent}) == 2,
        "changed synthetic execution",
    )


def smoke(folder):
    """Two independent local generations on the exact same synthetic Git snapshot."""
    from scripts import aetheros_linked_smoke as fixture

    folder.mkdir(mode=0o700)
    from tempfile import TemporaryDirectory

    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        job = fixture.exercise(root, "q8", statement=True)
        save_new(folder / "workbench.json", job)
        ticket = root / "ticket.json"
        save_new(ticket, dict(issue=fixture.ISSUE, examples=fixture.EXAMPLES))
        report = evaluate(Repository.open(root / "billing"), ticket, folder / "evaluation.json")
        compare_smoke(job, report)
        return dict(matched=True, scope="synthetic_only", revision=job["revision"])


def sources(path):
    raw = load(path)
    require(
        type(raw) is dict and set(raw) == set(pool.SOURCES),
        "supply the registered local Git sources",
    )
    return {name: Path(raw[name]).resolve(strict=True) for name in pool.SOURCES}


def reserve(sources_file, private, public_path, verify):
    roots = sources(sources_file)
    pool.external(private)
    plan, _, _ = historical.validate_artifacts()
    dev = ledger.development(plan)
    require(
        fingerprint(dev) == fingerprint(load(EV / "development.json")),
        "unrecognized development set",
    )
    sha = dev["cases_sha256"]
    prior = pool.prior_cases(roots)
    if verify:
        public = load(public_path)
        pool.verify(private, public, roots, prior, sha)
    else:
        require(not public_path.exists() and not private.exists(), "use unused output paths")
        tips = {name: pool.source_tip(path, name) for name, path in roots.items()}
        rows = pool.select(roots, tips, prior)
        public = pool.seal(private, tips, rows, sha)
        pool.check_public(public, sha)
        save_new(public_path, public)
    return public


def inventory():
    """Inspect local content pins. No daemon-side image pulls, weights or generation."""
    from subprocess import TimeoutExpired
    from tempfile import TemporaryDirectory

    from aetheros.history import eleven_model, evidence_read, search_v3
    from aetheros.history.admit_catalog import PYTEST_IMAGE
    from aetheros.integrations.hermes.proposal_runtime import AdmissionError, _control
    from aetheros.workbench.grounded_revision import descriptor
    from aetheros.workbench.local_deployment import inventory as installed

    local = eleven_model.local
    manifests = installed(local.ROOT)
    verified = True
    try:
        eighteen.linked.transport(eighteen.MODEL)._mounts(eighteen.MODEL.arm)
        local.q.files(local.ROOT)
    except (OSError, ValueError, KeyError):
        verified = False
    encoder = True
    try:
        search_v3.bge.verify(search_v3.MODELS)
    except (OSError, ValueError, KeyError):
        encoder = False
    pins = {
        "model": local.q.IMAGE,
        "encoder": search_v3.IMAGE,
        "test": PYTEST_IMAGE,
        "mcp": evidence_read.locator.MCP_IMAGE,
    }
    missing = []
    with TemporaryDirectory() as home:
        for name, pin in pins.items():
            try:
                identity = _control(home, "image", "inspect", "--format={{.Id}}", pin)
            except (OSError, AdmissionError, TimeoutExpired):
                identity = None
            if identity != pin.encode():
                missing.append(name)
    return dict(
        policy=descriptor(),
        q8=dict(model=eighteen.MODEL.name, manifest=eighteen.MODEL.pin, verified=verified),
        coder=dict(
            status="not_run",
            local_manifests=sum(
                k.startswith(("qwen2.5-coder:", "qwen3-coder:")) for k in manifests
            ),
        ),
        encoder=dict(model=search_v3.bge.MODEL, verified=encoder),
        images=pins,
        missing_images=missing,
        paid_calls=0,
        downloads=0,
    )


PINS = {
    "development.json": "15b8d66233e69d2507db89d9d6ba0e58493534303bbfda0206694adfb48fd09b",
    "evaluation.json": "8d33049338cea13c0e9e997772f16d22066e55d9a4587adcf9fafbe7a75aedfd",
    "parity.json": "635cd8beaeec0b58d683b973c53f7d9f07a926ccc10167071ddbc3608e33d136",
    "pool.json": "ebf644c9e89802bb580fa16ac20088aff534eb9b4228c0939ab2c842bf26f60e",
    "protocol.md": "466e41a44c97139723ee803377580159f3a9cfdb5aa83ebe1866ac31d196e04a",
    "recount.json": "1a1f54966cace5673f30bba14bf3704fca0661f40b995f65862831cb534f1450",
    "replay.json": "976dfb6a2863db3dd25eebfc775ccd9b51234bf1675a08db120eb9a8ca35f418",
    "reserve-addendum.md": "c3328eef8735dc9538438ff97a7bebda772591256e4272756ab338363af6ca07",
    "resources.json": "feea2a8527a6c79c7bcd23b17156a59b6cec5a5f5bd4aacd0a3d9c87b7f0ffd6",
    "workbench.json": "c6cbd2306bdc83fc69a698842f2fe80e070c84a2b2f67ba9d54c14b9f61f58ce",
}


def check():
    from aetheros.history.snapshot import digest
    from aetheros.workbench.grounded_revision import descriptor

    for name, checksum in PINS.items():
        require(digest((EV / name).read_bytes()) == checksum, "changed R4-19 evidence " + name)
    dev = load(EV / "development.json")
    record = load(EV / "recount.json")
    breakdown = ledger.check(dev, record, *historical.validate_artifacts())
    ledger.check_replay(load(EV / "replay.json"), record)
    resources = load(EV / "resources.json")
    require(resources["policy"] == descriptor(), "policy drift")
    compare_smoke(load(EV / "workbench.json"), load(EV / "evaluation.json"))
    parity = load(EV / "parity.json")
    require(
        len(parity) >= 6
        and all(
            fingerprint(case["workbench"]) == fingerprint(case["evaluation"])
            and case["evaluation"]["policy"] == descriptor()["version"]
            for case in parity.values()
        ),
        "workbench / evaluation mismatch",
    )
    summary = load(EV / "pool.json")
    pool.check_public(summary, dev["cases_sha256"])
    return dict(
        metrics=record["metrics"],
        breakdown=breakdown,
        fixed_reply_checks=len(parity),
        development_cases=len(dev["cases"]),
        reserve=summary,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    sub.add_parser("check", help="verify committed evidence, no Git roots or model required")
    sub.add_parser("inventory", help="inspect the local model layers and Docker image IDs")
    probe = sub.add_parser("smoke", help="run both offline adapters on a new synthetic Git fixture")
    probe.add_argument("--output", type=Path, required=True)
    replay = sub.add_parser("replay", help="reconstruct the public decisions without new inference")
    replay.add_argument("repositories", nargs=4, type=Path)
    live = sub.add_parser("evaluate", help="run one public ticket on the offline Qwen3 8B backend")
    live.add_argument("repository", help="local Git path or path::full_commit_id")
    live.add_argument("ticket", type=Path, help="JSON object containing issue and examples only")
    live.add_argument("--output", type=Path, required=True)
    for name in ("reserve", "verify-reserve"):
        cmd = sub.add_parser(name)
        cmd.add_argument(
            "--sources",
            type=Path,
            required=True,
            help="private mapping of upstream names to local Git roots",
        )
        cmd.add_argument(
            "--private", type=Path, required=True, help="private folder outside this checkout"
        )
        cmd.add_argument(
            "--summary", type=Path, required=True, help="public commitments and inventory only"
        )
    args = parser.parse_args()
    if args.mode == "check":
        result = check()
    elif args.mode == "inventory":
        result = inventory()
    elif args.mode == "smoke":
        result = smoke(args.output)
    elif args.mode == "evaluate":
        result = evaluate(Repository.open(args.repository), args.ticket, args.output)
    elif args.mode == "replay":
        check()
        plan, batch, _ = historical.validate_artifacts()
        roots = {p.name.removesuffix(".git"): p for p in args.repositories}
        require(
            set(roots) == {t["repo"] for t in eighteen.tasks()},
            "require all development repositories",
        )
        decisions = asyncio.run(nineteen.replay(roots, plan, batch))
        require(
            fingerprint(decisions) == fingerprint(load(EV / "replay.json")), "public replay drift"
        )
        result = dict(
            tasks=len(decisions["decisions"]),
            matched=True,
            turns=sum(len(x["prompts"]) for x in decisions["decisions"].values()),
        )
    else:
        result = reserve(args.sources, args.private, args.summary, args.mode == "verify-reserve")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
