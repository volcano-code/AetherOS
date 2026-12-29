#!/usr/bin/env python3
"""Local engineering check of the disclosed bytes2human example. No application or approval."""

import argparse
import asyncio
import json
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.history.admit_runner import fingerprint, hashes  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402
from aetheros.history.snapshot import digest  # noqa: E402
from scripts import aetheros_causal_delivery as workbench, aetheros_causal_propose as local  # noqa: E402

EV = workbench.EV.parents[1] / "search/preview"
native = workbench.native
load = workbench.bundle.load
SEALED = {
    "adaptive": "151899399a0f21b6bae9381151cf32a830ae1c0620c307cb3faf84eb364ab887",
    "rules": "cc744e937c322c9f0eaf5db44055901742f0b11280fdffca7cd5d604caa7545d",
}


def inputs(mode):
    case = workbench.registration()["tasks"]["N03"]
    ticket = load(EV / "ticket.json")
    same(ticket, {k: case[k] for k in ("issue", "examples")})
    contract = load(workbench.old.EV / "native/N03/contract.json")
    folder = EV / mode
    data = load(folder / "evidence.json")
    desc = contract["plan"]
    same(
        data["binding"],
        dict(
            format=local.FORMAT,
            search=local.causal_search.VERSION,
            context=local.causal_context.VERSION,
            repo=desc["repo"],
            revision=desc["parent_revision"],
            ticket=fingerprint(ticket),
            mode=mode,
            model=local.MODEL.pin if mode == "adaptive" else None,
        ),
    )
    require(data["context"]["lines"] == [546, 547, 548], "wrong module context")
    last = data["attempts"][-1]
    patch = folder / "proposal.patch"
    if data["status"] == "review":
        same(last["status"], "public_pass")
        require(patch.is_file() and not patch.is_symlink(), "missing patch")
        same(data["patch"], digest(patch.read_bytes()))
        same(last["patch"], fingerprint(patch.read_text()))
    else:
        require(
            not patch.exists() and data["patch"] is None and last["status"] != "public_pass",
            "unexpected patch",
        )
    return ticket, contract, data


def validate(data, contract, checks):
    plan = SimpleNamespace(description=contract["plan"], binding=fingerprint(contract["plan"]))
    same(checks["preview"], fingerprint(data))
    same(checks["patch"], data["patch"])
    if not data["patch"]:
        same(checks["runs"], {})
        return {}
    runs = checks["runs"]
    same(list(runs), ["parent", "candidate", "reference"])
    require(
        len(
            {row["run"] for row in runs.values()}
            | {contract[k]["run"] for k in ("parent", "reference")}
        )
        == 5,
        "reused execution",
    )
    results = {}
    for k, row in runs.items():
        src = row["source"] if k == "candidate" else contract[k]["source"]
        native.verify_receipt(plan, src, None, row)
        same(row["collection"], contract["parent"]["collection"])
        same(row["total"], contract["parent"]["collected"])
        if k != "candidate":
            same(row["failed_indices"], contract[k]["failed_indices"])
        results[k] = dict(
            passed=row["total"] - row["failed"], total=row["total"], failures=row["failed_indices"]
        )
    return results


def replay(mode, root, *, execute=False, record=False):
    ticket, contract, data = inputs(mode)
    output = EV / mode / "native.json"
    require(not record or (execute and root and not output.exists()), "require fresh native checks")
    checks = None if record else load(output)
    if not record:
        same(fingerprint(checks), SEALED[mode])
    if root:
        spec = str(root) + "::" + data["binding"]["revision"]
        repo = local.Repository.open(spec)
        same(repo.key, data["binding"]["repo"])
        _, delta, modules = asyncio.run(
            local.preview(
                repo, local.parse(ticket), data["binding"], recorded=data, execute=execute
            )
        )
        fresh = dict(preview=fingerprint(data), patch=data["patch"], runs={})
        if modules:
            same(digest(delta), data["patch"])
            desc = contract["plan"]
            plan = native.plan_for(spec, desc["revision"], desc["suite"], [])
            same(plan.description, desc)
            for name, files in [
                ("parent", plan.parent),
                ("candidate", plan.parent | modules),
                ("reference", plan.reference),
            ]:
                if execute:
                    fresh["runs"][name] = native.run(plan, files, None)
                if checks is not None:
                    same(fingerprint(hashes(files)), checks["runs"][name]["source"])
        if execute:
            result = validate(data, contract, fresh)
            if record:
                save_new(output, fresh)
                checks = fresh
            else:
                same(result, validate(data, contract, checks))
    report = validate(data, contract, checks)
    return dict(digest=fingerprint(data), mode=mode, status=data["status"], results=report)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--mode", choices=("rules", "adaptive"), default="rules")
    p.add_argument("--root", type=Path, help="local boltons Git directory")
    p.add_argument("--execute", action="store_true")
    p.add_argument("--record", action="store_true")
    a = p.parse_args()
    require(a.root or not a.execute, "--execute needs --root")
    print(json.dumps(replay(a.mode, a.root, execute=a.execute, record=a.record)))


if __name__ == "__main__":
    main()
