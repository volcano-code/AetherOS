"""R5-01 disclosed development regression. Generation reads only parent code and public evidence."""

from dataclasses import asdict
from pathlib import Path

from aetheros.workbench import atomic_edit, atomic_agent, execution_context, long_agent, autopilot
from . import eighteen, study_protocol as protocol, twenty
from .admission import require, save_new
from .admit_runner import fingerprint
from .fourteen_score import same
from .snapshot import digest

BASE = eighteen.ROOT / "docs/evidence/r4-25"
EV = BASE.parent / "r5-01"
PUBLIC = "fe1de624eafd297cdd019657690419ba19fd616797eebd303ddeb1ce6ee2f8a0"
LOCATION = "05de04a933cbcc1546485b4b5ea86932f62a99ef6134e1d0c52ed33b82a61eba"


def inputs():
    data = twenty.load(BASE / "public.json")
    batch = twenty.load(BASE / "frozen.json")
    require(fingerprint(data) == PUBLIC and fingerprint(batch) == LOCATION, "prior batch drift")
    return data, batch


def plan():
    data, _ = inputs()
    source = protocol.sources()
    for name in ("edit_policy", "atomic_edit", "atomic_agent", "delivery_agent"):
        key = "aetheros/workbench/" + name + ".py"
        source[key] = digest((eighteen.ROOT / key).read_bytes())
    source["aetheros/history/atomic_study.py"] = digest(Path(__file__).read_bytes())
    return dict(
        scope="disclosed_development_fixed_locations",
        policy=atomic_edit.VERSION,
        public=PUBLIC,
        locations=LOCATION,
        tasks=list(data["tickets"]),
        rounds=atomic_agent.ROUNDS,
        model=asdict(eighteen.MODEL),
        options=long_agent.transport(eighteen.MODEL).OPTIONS,
        source=source,
        stop="first public pass or unconfirmed run; no rules or rerolls",
    )


def verify(registration, records):
    same(plan(), registration)
    require(list(records) == registration["tasks"], "incomplete population")
    _, batch = inputs()
    for key, item in records.items():
        location = batch["records"][key]["audit"]["location"]
        require(
            item["location"] == fingerprint(location) and item["key"] == key, "different location"
        )
        rows = item["attempts"]
        require(
            0 <= len(rows) <= atomic_agent.ROUNDS
            and bool(rows) == (location["choice"] is not None),
            "missing attempt",
        )
        for i, r in enumerate(rows):
            t = r["turn"]
            require(
                t["model"] == eighteen.MODEL.pin
                and t["version"] == "0.13.4"
                and t["sha256"] == fingerprint({k: v for k, v in t.items() if k != "sha256"})
                and t["usage"]["prompt_tokens"] + t["usage"]["completion_tokens"]
                == t["usage"]["total_tokens"]
                and 0 < t["usage"]["completion_tokens"] <= long_agent.LIMIT
                and t["elapsed_ms"] >= 0,
                "invalid model receipt",
            )
            require(
                r["executed"] is (r.get("observed") is not None)
                and r["status"] in ("rejected", "failed", "public_pass", "inconclusive")
                and (r["status"] in ("public_pass", "failed")) == r["executed"]
                and (r["status"] not in ("public_pass", "inconclusive") or i == len(rows) - 1),
                "invalid execution receipt",
            )
        require(
            bool(item["program"]) == bool(rows and rows[-1]["status"] == "public_pass"),
            "submission mismatch",
        )
        require(
            not rows
            or len(rows) == atomic_agent.ROUNDS
            or rows[-1]["status"] in ("public_pass", "inconclusive"),
            "short run",
        )


async def decide(key, item, location, roots, ask, trace):
    choice = location["choice"]
    record = dict(key=key, location=fingerprint(location), attempts=[], program=None)
    if choice is None:
        return record, None
    repo, ticket = protocol.inputs(roots, item)
    hit = location["probes"][choice]
    rows, proposal = await atomic_agent.solve(repo, ticket, hit, ask, trace=trace)
    record["attempts"] = rows
    if not proposal:
        return record, None
    program = execution_context.bundle(repo, hit, proposal["code"])
    record.update(program=digest(program.encode()))
    return record, program


async def run(folder, roots):
    registration = twenty.load(EV / "plan.json")
    same(plan(), registration)
    data, batch = inputs()
    require(
        set(roots) == {v["repo"] for v in data["tickets"].values()},
        "six distinct checkouts required",
    )
    profile = eighteen.MODEL
    client = long_agent.transport(profile)
    client._mounts(profile.arm)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    records = {}
    for key, item in data["tickets"].items():
        location = batch["records"][key]["audit"]["location"]
        path = folder / (key + ".json")
        started = folder / (key + ".started")
        if path.exists():
            records[key] = twenty.load(path)
            require(started.read_text() == fingerprint(registration), "unregistered record")
            continue
        print(key, "start", flush=True)
        with started.open("x") as stream:
            stream.write(fingerprint(registration))
        if location["choice"] is None:
            record, _ = await decide(key, item, location, roots, None, None)
        else:
            async with client.session(profile.arm) as (complete, session):
                require(session["version"] == "0.13.4", "runtime drift")
                model = autopilot.requester(client, profile.arm, complete)

                async def ask(prompt):
                    answer, error, turn = await model(prompt)
                    print(
                        key,
                        prompt["stage"],
                        turn["usage"]["completion_tokens"],
                        turn["elapsed_ms"],
                        flush=True,
                    )
                    return answer, error, turn

                record, _ = await decide(
                    key, item, location, roots, ask, execution_context.spectrum
                )
            require(session["removed"] and session["exited"], "incomplete session")
        save_new(path, record)
        records[key] = record
        print(key, "sealed", [(r["status"], r["error"]) for r in record["attempts"]], flush=True)
    verify(registration, records)
    save_new(
        folder / "frozen.json",
        dict(registration=fingerprint(registration), records=records, seal=fingerprint(records)),
    )
