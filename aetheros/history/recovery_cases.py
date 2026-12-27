"""Reproduce real, already disclosed development failures without reading any hidden examples."""

from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.workbench import (
    autopilot,
    compact_edit,
    execution_context,
    repair_feedback,
    statement_edit,
)
from . import twentyone as previous
from .admission import require
from .admit_runner import fingerprint
from .fourteen_trace import failures

GROUPS = {"original": ("E04", "E05", "E06"), "guided": ("E01", "E03", "E06", "E07")}
ARCHIVE = "9836912b5f639a4b3a659b01d9033abf49e20131362ad26a02055e01e5b08c6e"


def evidence(record, ticket):
    location = record["audit"]["location"]
    pick = location["probes"][location["choice"]]
    a = record["audit"]["arms"]["agent"]
    first = a["attempts"][0]
    reject = [r for r in a["rejected"] if "strategy" in r]
    require(first["origin"] == "model" and first["failed"], "not an executed model failure")
    step = next(i for i, r in enumerate(reject, 1) if r["error"] == "wrong_result")
    turn = a["turns"][step]
    require(
        turn["sha256"] == fingerprint({k: v for k, v in turn.items() if k != "sha256"})
        and turn["model"] == previous.base.MODEL.pin
        and turn["finish"] == "stop"
        and a["sites"] == pick["sites"]
        and first["failed"] == failures(first["events"], ticket.expected)
        and first["regressed"]
        == sorted(set(first["failed"]) - set(failures(pick["observations"], ticket.expected))),
        "unmatched failed model execution",
    )
    return pick, first, turn, step


def cases():
    data = previous.load(previous.base.EV / "plan.json")
    for name, folder in (("original", previous.base.EV), ("guided", previous.GUIDED)):
        batch = previous.load(folder / "frozen.json")
        for task in previous.base.tasks():
            key = task["id"]
            if key not in GROUPS[name]:
                continue
            sample = previous.base.CASES[key]
            ctrl = data["controls"][key]

            def public(seq):
                return [seq[i] for i in ctrl["public"]]

            ticket = autopilot.Ticket(
                sample.issue,
                public(sample.rows),
                public(ctrl["after"]),
                public(ctrl["before"]),
                sample.driver,
            )
            yield name, task, batch["records"][key], ticket


def summary(row, ticket):
    hit, attempt, turn, i = evidence(row, ticket)
    return dict(
        first_run=i,
        patch=attempt["patch"],
        turn=turn["sha256"],
        broken=attempt["failed"],
        regressed=attempt["regressed"],
        trace=fingerprint(attempt["events"]),
        sites=fingerprint(hit["sites"]),
    )


def check_archive():
    result = {name: {} for name in GROUPS}
    for name, t, record, ticket in cases():
        result[name][t["id"]] = summary(record, ticket)
    return result


def published():
    return previous.load(previous.base.EV.parent / "r4-22" / "history.json")


def verify(data, roots=None, execute=False):
    require(not execute or roots, "parent snapshots required to execute")
    require(fingerprint(data) == ARCHIVE, "changed development receipt")
    expected = reconstruct(roots, execute) if roots else check_archive()
    for name, group in expected.items():
        for key, facts in group.items():
            require(all(data[name][key][k] == v for k, v in facts.items()), "trace mismatch")
    return ARCHIVE


def replay(repo, ticket, record, execute):
    hit, attempt, turn, i = evidence(record, ticket)
    sites = hit["sites"]
    answer = parse_protocol_json(turn["response"].encode())
    if "edits" in attempt:
        edits = attempt["edits"]
        changes, _, patch = compact_edit.apply(repo, sites, edits)
        require(list(answer.values()) == [e["new"] for e in edits], "different expression response")
    else:
        edits = answer["edits"]
        changes = statement_edit.apply(repo, sites, edits)
        _, patch = statement_edit.render(repo, sites, changes)
    require(attempt["patch"] == fingerprint(patch), "proposal digest mismatch")
    text = execution_context.bundle(repo, hit, changes)
    driver = ticket.driver(sites["A"])
    key = fingerprint([text, driver, ticket.inputs])
    matches = [r["result"] for r in record["stream"] if r["request"] == key]
    require(matches == [attempt["events"]], "unbound public test execution")
    if execute:
        observed = execution_context.spectrum(text, driver, ticket.inputs)
        require(fingerprint(observed) == fingerprint(attempt["events"]), "failed execution drift")
    return repair_feedback.capture(
        ticket=ticket,
        sites=sites,
        before=hit["observations"],
        patch=fingerprint(patch),
        program=text,
        edits=edits,
        after=attempt["events"],
    )


def reconstruct(roots, execute=True):
    results = check_archive()
    for name, task, record, ticket in cases():
        repo = previous.base.Repository.open(str(roots[task["repo"]]) + "::" + task["parent"])
        proof = replay(repo, ticket, record, execute)
        results[name][task["id"]].update(
            receipt=proof["receipt"],
            batch=proof["batch"],
            syntax=proof["syntax"],
            paths=proof["paths"],
            exits=[row["line"] for row in proof["cases"]],
            passing=proof["passing"],
        )
    return results
