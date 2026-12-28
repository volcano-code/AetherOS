"""One standalone short edit per selected parent. No prior answers, repairs or fallback."""

from pathlib import Path
from . import atomic_study as study
from .admission import require, save_new
from .admit_runner import fingerprint
from .fourteen_score import same
from .fourteen_trace import failures
from .snapshot import digest
from aetheros.workbench import focus_edit as focus, atomic_edit as editor, recovery_agent

EV = study.EV / "focus"


def plan():
    return dict(
        parent=fingerprint(study.plan()),
        version=focus.VERSION,
        rounds=1,
        tasks=study.plan()["tasks"],
        scope="disclosed_development_single_expression",
        sources={p.name: digest(p.read_bytes()) for p in map(Path, (__file__, focus.__file__))},
    )


async def decide(key, item, location, roots, ask, trace):
    record = dict(key=key, location=fingerprint(location), attempts=[], program=None)
    if location["choice"] is None:
        return record, None
    repo, ticket = study.protocol.inputs(roots, item)
    hit = location["probes"][location["choice"]]
    sites = hit["sites"]
    sources = editor.sources(repo, sites)
    table = focus.catalog(sources)
    require(table, "no expression available")
    answer, error, turn = await ask(focus.prompt(ticket, sources, table))
    row = dict(
        stage="edit", turn=turn, status="rejected", layer="response", error=error, executed=False
    )
    record["attempts"].append(row)
    if error:
        return record, None
    try:
        edits = focus.decode(table, answer)
        code, _, diff = editor.render(repo, sites, edits)
        syntax = recovery_agent.syntax(code)
    except editor.EditError as exc:
        row.update(layer=exc.layer, error=exc.code)
        return record, None
    except (SyntaxError, OverflowError, RecursionError, UnicodeError):
        row.update(layer="syntax", error="invalid_code")
        return record, None
    program = study.execution_context.bundle(repo, hit, code)
    observed = trace(program, ticket.driver(sites["A"]), ticket.inputs)
    row.update(
        patch=fingerprint(diff),
        syntax=syntax,
        layer="execution",
        observed=observed,
        executed=observed is not None,
    )
    if observed is None:
        row.update(error="incomplete_execution", status="inconclusive")
        return record, None
    bad = failures(observed, ticket.expected)
    if bad:
        row.update(error="wrong_result", status="failed", failed=bad)
        return record, None
    row.update(status="public_pass")
    record.update(program=digest(program.encode()))
    return record, program


def verify(registration, records):
    same(registration, plan())
    require(list(records) == registration["tasks"], "incomplete population")
    _, previous = study.inputs()
    for key, item in records.items():
        location = previous["records"][key]["audit"]["location"]
        require(
            item["location"] == fingerprint(location)
            and key == item["key"]
            and len(item["attempts"]) == int(location["choice"] is not None),
            "changed population",
        )
        for row in item["attempts"]:
            t = row["turn"]
            require(
                t["version"] == "0.13.4"
                and t["model"] == study.eighteen.MODEL.pin
                and t["sha256"] == fingerprint({k: v for k, v in t.items() if k != "sha256"})
                and row["executed"] is (row.get("observed") is not None)
                and row["executed"] is (row["status"] in ("failed", "public_pass"))
                and bool(item["program"]) == (row["status"] == "public_pass"),
                "bad receipt",
            )


async def run(folder, roots):
    registration = study.twenty.load(EV / "plan.json")
    same(plan(), registration)
    data, previous = study.inputs()
    require(set(roots) == {item["repo"] for item in data["tickets"].values()}, "invalid checkouts")
    profile = study.eighteen.MODEL
    client = study.long_agent.transport(profile)
    client._mounts(profile.arm)
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    records = {}
    async with client.session(profile.arm) as (complete, session):
        require(session["version"] == "0.13.4", "runtime drift")
        ask = study.autopilot.requester(client, profile.arm, complete)
        for key, item in data["tickets"].items():
            location = previous["records"][key]["audit"]["location"]
            print(key, "start", flush=True)
            record, _ = await decide(
                key, item, location, roots, ask, study.execution_context.spectrum
            )
            save_new(folder / (key + ".json"), record)
            records[key] = record
            print(
                key, "sealed", [(r["status"], r["error"]) for r in record["attempts"]], flush=True
            )
    require(session["removed"] and session["exited"], "incomplete session")
    verify(registration, records)
    save_new(
        folder / "frozen.json",
        dict(registration=fingerprint(registration), records=records, seal=fingerprint(records)),
    )
