"""Optional new developer-only Qwen3/Coder run of R4-22. Never extend an opened blind cohort."""

from contextlib import AsyncExitStack
from pathlib import Path
from time import monotonic_ns

from aetheros.workbench import local_deployment as deploy, local_execution, vector_index
from . import (
    model_gate as gate,
    repair_study as study,
    study_protocol as protocol,
    study_score as scoring,
    twentyone,
)
from .admission import require, save_new
from .admit_runner import fingerprint
from .fifteen_score import verify_read
from .seventeen_score import grade
from .snapshot import digest
from .study_ledger import Ledger
from .twenty import load

VERSION = study.VERSION
Q8 = gate.Q8
ARMS = ("q8", "coder")


def profiles(qwen, coder):
    require(
        qwen == Q8
        and isinstance(coder, deploy.models.Profile)
        and coder.arm == "coder"
        and coder.pin != qwen.pin,
        "two distinct deployments required",
    )
    return {p.arm: p for p in (qwen, coder)}


def prepare(paths):
    require(set(paths) == set(ARMS) and all(paths.values()), "two readiness files required")
    documents = {}
    roots = {}
    for name, path in paths.items():
        data = load(path)
        profile, root = deploy.validate(data)
        require(name == profile.arm, "wrong model role")
        record = {k: data[k] for k in ("profile", "turn", "session")}
        gate.verify_ready(record, profile)
        documents[name] = dict(ready=record, layers=gate.layers(root, profile))
        roots[name] = root
    return documents, roots


def registration(documents):
    data = load(protocol.EV / "public.json")
    fixed = load(protocol.EV / "plan.json")
    protocol.validate(data, fixed)
    hydrated = profiles(*(deploy.models.Profile(**documents[k]["ready"]["profile"]) for k in ARMS))
    for name, profile in hydrated.items():
        gate.verify_ready(documents[name]["ready"], profile)
        gate.check_layers(documents[name]["layers"], profile)
        require(
            study.runtime.transport(profile).OPTIONS == fixed["options"],
            "inference parameters changed",
        )
    return dict(
        scope="development",
        tasks=fixed["tasks"],
        models=list(ARMS),
        arms=list(ARMS),
        shard_size=12,
        requests=4,
        limits=fixed["limits"],
        options=fixed["options"],
        sources=fixed["sources"],
        code=digest(Path(__file__).read_bytes()),
        inputs=fingerprint(data),
        deployments=documents,
    )


def same_conditions(left, right):
    def evidence(record):
        audit = record["audit"]
        return (
            record["index"],
            audit["location"],
            audit["pure_location"],
            {
                k: {name: value for name, value in audit["arms"][k].items() if name != "proofs"}
                for k in study.CONTROLS
            },
        )

    require(
        fingerprint(evidence(left)) == fingerprint(evidence(right)),
        "different input, location or rule outcomes",
    )


async def generate(repo, ticket, index, profile, root, claim):
    client = study.runtime.transport(profile, root)
    get = session = None
    timing = {}
    start = monotonic_ns()
    async with AsyncExitStack() as stack:

        async def ask(arm, prompt):
            nonlocal session, get
            require(arm == "agent", "unexpected model path")
            if get is None:
                complete, session = await stack.enter_async_context(client.session(profile.arm))
                require(session["version"] == VERSION, "unexpected runtime")
                get = study.runtime.autopilot.requester(client, profile.arm, complete)
            claim.start(profile.arm, prompt)
            answer, error, receipt = await get(prompt)
            claim.received(receipt)
            return answer, error, receipt

        result, _ = await study.pair(
            repo,
            ticket,
            ["agent"],
            index,
            study.runtime.ctx.spectrum,
            local_execution.read,
            ask,
            timing,
        )
    require(session is None or session["removed"] and session["exited"], "incomplete session")
    timing["total_ms"] = (monotonic_ns() - start) // 1_000_000
    return dict(result, session=session, timing=timing)


def turns(record):
    return record["audit"]["arms"]["agent"]["turns"]


def _check(rec, profile, seen):
    session = rec["session"]
    history = turns(rec)
    require(len(history) <= 4 and bool(session) == bool(history), "invalid session")
    if session:
        require(
            session["version"] == VERSION
            and session["arm"] == profile.arm
            and session["removed"]
            and session["exited"]
            and session["session_sha256"] not in seen,
            "unconfirmed session",
        )
        seen.add(session["session_sha256"])
    for event in history:
        require(
            event["version"] == VERSION
            and event["model"] == profile.pin
            and event["sha256"] not in seen,
            "wrong or repeated turn",
        )
        seen.add(event["sha256"])
    for name, arm in rec["audit"]["arms"].items():
        study.verify_arm(name, arm)


async def run(folder, roots, paths):
    folder = Path(folder)
    documents, locations = prepare(paths)
    plan = registration(documents)
    public = load(protocol.EV / "public.json")
    if not folder.exists():
        db = Ledger.create(folder, plan)
    else:
        db = Ledger(folder, plan)
    state = db.status()
    require(not state["unknown"] and not state["interrupted"], "incomplete slot; do not retry")
    index = vector_index.VectorIndex(path=folder / "index.sqlite")
    for key in state["waiting"]:
        repo, ticket = protocol.inputs(roots, public["tickets"][key])
        claim = db.claim(key)
        records = {}
        for name in ARMS:
            profile = deploy.models.Profile(**documents[name]["ready"]["profile"])
            selected = index if name == "q8" else twentyone._RecordedIndex(records["q8"]["index"])
            records[name] = await generate(repo, ticket, selected, profile, locations[name], claim)
        same_conditions(*records.values())
        claim.seal(records, [turn for r in records.values() for turn in turns(r)])
    result = dict(plan=fingerprint(plan), records=db.complete())
    _validate(public, plan, result)
    save_new(folder / "sealed.json", result)
    return fingerprint(result)


def _validate(public, plan, batch):
    require(
        batch.get("plan") == fingerprint(plan)
        and list(batch["records"]) == plan["tasks"]
        and set(plan["models"]) == set(ARMS)
        and public == load(protocol.EV / "public.json")
        and plan == registration(plan["deployments"]),
        "incomplete or changed comparison",
    )
    seen = set()
    for row in batch["records"].values():
        require(list(row) == list(ARMS), "missing profile")
        for name, rec in row.items():
            profile = deploy.models.Profile(**plan["deployments"][name]["ready"]["profile"])
            _check(rec, profile, seen)
        same_conditions(*row.values())


async def replay(repo, ticket, rec, profile, seen):
    client = study.runtime.transport(profile)
    model = iter(turns(rec))
    arms = rec["audit"]["arms"]
    proofs = iter(
        parts
        for name in (*study.CONTROLS, "agent")
        for parts in arms[name].get("proofs", {}).values()
    )
    trace = iter(rec["stream"])

    async def ask(arm, prompt):
        value = next(model, None)
        require(value is not None and arm == "agent", "missing turn")
        answer, error = client.verify(prompt, value, profile.arm)
        return answer, error, value

    def read(cite, text):
        value = next(proofs, None)
        require(value is not None, "missing evidence")
        return verify_read(cite, text, value, seen)

    def execute(text, driver, rows):
        row = next(trace, None)
        require(
            row and row["request"] == fingerprint([text, driver, rows]), "different public probe"
        )
        return row["result"]

    actual, programs = await study.pair(
        repo, ticket, ["agent"], twentyone._RecordedIndex(rec["index"]), execute, read, ask
    )
    require(
        not list(trace)
        and not list(proofs)
        and not list(model)
        and fingerprint(actual)
        == fingerprint({k: v for k, v in rec.items() if k not in ("session", "timing")}),
        "public replay mismatch",
    )
    return programs


def compare(rows):
    a, b = ({k for k, x in rows.items() if x[m]["independent"]} for m in ARMS)
    return dict(
        both=sorted(a & b),
        q8_only=sorted(a - b),
        coder_only=sorted(b - a),
        neither=sorted(set(rows) - a - b),
        net=len(b) - len(a),
    )


async def score(roots, plan, public, batch):
    _validate(public, plan, batch)
    seen = set()
    programs = {}
    for k, pair in batch["records"].items():
        programs[k] = {}
        repo, ticket = protocol.inputs(roots, public["tickets"][k])
        for name, item in pair.items():
            profile = deploy.models.Profile(**plan["deployments"][name]["ready"]["profile"])
            programs[k][name] = await replay(repo, ticket, item, profile, seen)
    # Both complete seals and all public decisions must agree before opening any held-out row.
    cohort = protocol.eighteen
    controls = load(cohort.EV / "plan.json")
    require(fingerprint(controls) == public["commitment"], "different held-out set")
    rows, grades = {}, {}
    for task in cohort.tasks():
        key = task["id"]
        rows[key] = {}
        grades[key] = {}
        for name, item in batch["records"][key].items():
            audit = item["audit"]
            result = grade(
                task, controls["controls"][key], audit, programs[key][name], cohort=cohort
            )
            grades[key][name] = result
            rows[key][name] = scoring.item(
                audit["arms"]["agent"], result["arms"]["agent"], result["located"]
            )
    require(list(rows) == plan["tasks"], "unmatched results")
    return dict(
        seal=fingerprint(batch),
        outcomes=compare(rows),
        rows=rows,
        grades=grades,
        metrics={m: scoring.totals([v[m] for v in rows.values()]) for m in ARMS},
    )
