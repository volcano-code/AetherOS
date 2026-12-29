#!/usr/bin/env python3
"""Register and run independent, plain JSON tickets with the shipped preview CLI."""

import argparse
from collections import Counter
from pathlib import Path
import re
import sys
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aetheros.history import causal_transfer as panel  # noqa: E402
from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.history.admit_runner import fingerprint  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402
from aetheros.history.snapshot import digest  # noqa: E402
from scripts import aetheros_causal_propose as preview  # noqa: E402

EV = panel.EV.parent / "direct"
prior = panel.prior
read = panel.read
MODES = ("rules", "adaptive")


def policy():
    config = read(EV / "policy.json")
    same(config["protocol"], digest((EV / "protocol.md").read_bytes()))
    same(config["model"], preview.MODEL.pin)
    same(config["version"], preview.causal_refine.VERSION)
    same(config["modes"], list(MODES))
    same(config["inherited"], fingerprint(panel.policy()))
    root = prior.base.eighteen.ROOT
    for path, sha in config["runtime"].items():
        same(digest((root / path).read_bytes()), sha)
    return config


def ticket_path(key):
    require(re.fullmatch("F0[1-6]", key), "unknown ticket")
    return EV / "tickets" / (key + ".json")


def load_ticket(path, meta):
    require(set(meta) == {"repo", "parent", "sha256"}, "extra public fields")
    # JSON key order inside an argument can affect the result of a Python call.
    same(digest(path.read_bytes()), meta["sha256"])
    raw = preview.delivery_bundle.load(path)
    item = preview.parse(raw)
    require(item.adapter == "return ENTRY(*x)" and len(item.inputs) == 4, "ordinary calls only")
    require(
        item.actual[:3] != item.expected[:3] and item.actual[3] == item.expected[3],
        "missing control",
    )
    return dict(
        repo=meta["repo"],
        parent=meta["parent"],
        issue=item.issue,
        adapter=item.adapter,
        inputs=item.inputs,
        actual=item.actual,
        expected=item.expected,
    )


def registration():
    config = policy()
    public = read(EV / "public.json")
    require(set(public) == {"commitment", "tasks"}, "unexpected manifest")
    tickets = {k: load_ticket(ticket_path(k), v) for k, v in public["tasks"].items()}
    data = dict(scope="blind", tickets=tickets, commitment=public["commitment"])
    prior.base.protocol.check_tickets(data)
    by_repo = Counter(t["repo"] for t in tickets.values())
    require(
        0 < len(tickets) <= config["cap"] and max(by_repo.values()) <= config["per_repo"],
        "task cap",
    )
    for field in ("parent", "issue"):
        values = {t[field] for t in tickets.values()}
        require(len(values) == len(tickets), "reused issue or parent")
        for folder in (panel.base.old.EV, panel.base.EV, panel.EV):
            other = read(folder / "public.json")
            require(values.isdisjoint(t[field] for t in other["tickets"].values()), "previous task")
    order = {k: list(MODES if i % 2 == 0 else reversed(MODES)) for i, k in enumerate(tickets)}
    return data, dict(
        scope="blind",
        tasks=list(tickets),
        policy=fingerprint(config),
        public=fingerprint(public),
        generator=digest(Path(__file__).read_bytes()),
        order=order,
    )


def inputs():
    data, plan = registration()
    same(plan, read(EV / "plan.json"))
    return data, plan


def source(root, ticket):
    return str(root) + "::" + ticket["parent"]


def slot_id(key, mode):
    require(mode in MODES, "unknown mode")
    return key + "-" + mode


def validate(plan, batch):
    prior.check_seal(plan, batch)
    for k, entry in batch["records"].items():
        require(
            set(entry) == {"key", "arms"} and list(entry["arms"]) == plan["order"][k], "arm order"
        )
        for mode, row in entry["arms"].items():
            same(row["key"], slot_id(k, mode))
            if "error" in row:
                require(
                    set(row) == {"key", "error"}
                    and re.fullmatch(r"[A-Za-z_]\w{0,79}", row["error"]),
                    "unknown error",
                )
                continue
            require(set(row) == {"key", "summary", "evidence", "patch"}, "unexpected record")
            evidence, summary = row["evidence"], row["summary"]
            same(summary["digest"], fingerprint(evidence))
            same(summary["mode"], mode)
            same(evidence["binding"]["mode"], mode)
            same(evidence["patch"], digest(row["patch"].encode()) if row["patch"] else None)
            same(summary["patch"], evidence["patch"])
            require(bool(row["patch"]) == (summary["status"] == "review"), "missing proposal")


def submit(folder, key, mode, spec, registration):
    name = slot_id(key, mode)
    path = folder / name
    marker = folder / (name + ".started")
    if marker.exists() and not (folder / (name + ".json")).exists():
        same(marker.read_text(), registration)
        row = dict(key=name, error="Interrupted")
    else:
        row = prior.resume(folder, name, registration)
        if row is not None:
            return row
        print(name, "start", flush=True)
        args = [
            "propose",
            "--source",
            spec,
            "--ticket",
            str(ticket_path(key)),
            "--output",
            str(path),
            "--refine",
        ]
        if mode == "rules":
            args.append("--rules-only")
        try:
            result = preview.run(args)
            patch = path / "proposal.patch"
            row = dict(
                key=name,
                summary=result,
                evidence=read(path / "evidence.json"),
                patch=patch.read_bytes().decode() if patch.is_file() else None,
            )
        except Exception as exc:
            # This position consumes its budget even when the CLI fails.
            row = dict(key=name, error=type(exc).__name__)
    prior.finish(folder, name, row)
    print(name, "sealed", flush=True)
    return row


def generate(data, plan, roots, folder):
    require(not (EV / "frozen.json").exists(), "batch sealed")
    folder.mkdir(mode=0o700, exist_ok=True)
    pin = fingerprint(plan)
    records = {}
    for key, item in data["tickets"].items():
        spec = source(roots[item["repo"]], item)
        arms = {mode: submit(folder, key, mode, spec, pin) for mode in plan["order"][key]}
        records[key] = dict(key=key, arms=arms)
    batch = dict(registration=pin, records=records, seal=fingerprint(records))
    validate(plan, batch)
    prior.write(folder / "frozen.json", batch)
    print("sealed", batch["seal"], flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    commands = p.add_subparsers(dest="command", required=True)
    commands.add_parser("register")
    commands.add_parser("check")
    run = commands.add_parser("generate")
    run.add_argument("--roots", nargs="+", type=Path, required=True)
    run.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    if a.command == "register":
        return save_new(EV / "plan.json", registration()[1])
    data, plan = inputs()
    if a.command == "check":
        validate(plan, read(EV / "frozen.json"))
        return
    roots = {p.stem: p for p in a.roots}
    require(
        len(roots) == len(a.roots) and {t["repo"] for t in data["tickets"].values()} <= set(roots),
        "incomplete histories",
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        generate(data, plan, roots, a.output)


if __name__ == "__main__":
    main()
