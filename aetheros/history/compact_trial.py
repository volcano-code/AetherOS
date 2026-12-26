"""Second fixed-cohort experiment after observing format failures. Never replace a primary row."""

from collections import Counter

from aetheros.workbench import compact_agent, decision_events
from . import eighteen_score, nineteen, twenty, twenty_audit, twenty_score
from .admission import require, save_new
from .admit_runner import fingerprint
from .fifteen_score import verify_read
from .fourteen_score import same
from .seventeen_score import grade, located
from .snapshot import digest
from .twenty import base, prior, runtime

SCOPE = "compact"
EV = twenty.EV / SCOPE
SOURCES = (
    "workbench/compact_agent",
    "workbench/compact_edit",
    "history/compact_trial",
    "history/twenty_audit",
)


def register(old):
    parent = twenty.load(twenty.EV / "plan.json")
    twenty.validate(parent, old)
    limits = compact_agent.descriptor()
    same(limits, dict(parent["limits"], version=compact_agent.VERSION))
    return dict(
        scope=SCOPE,
        primary_plan=fingerprint(parent),
        cases=parent["primary"],
        limits=limits,
        profile=parent["profile"],
        version=parent["version"],
        protocol=digest((EV / "protocol.md").read_bytes()),
        sources={s: digest((base.ROOT / "aetheros" / (s + ".py")).read_bytes()) for s in SOURCES},
    )


def validate(old, plan):
    require(fingerprint(plan) == fingerprint(register(old)), "compact registration drift")


def prerequisites(folder, old):
    """The given-location diagnosis must finish before the first supplementary request."""
    parent = twenty.load(twenty.EV / "plan.json")
    twenty.validate(parent, old)
    for scope in ("primary", "diagnostic"):
        batch = twenty.load(folder / scope / "frozen.json")
        report = twenty.load(folder / scope / "report.json")
        same(report, twenty_score.summarize(old, parent, batch, report["grades"], scope))


def check_record(old, k, record, seen):
    data = record["audit"]
    agent = data["arms"]["agent"]
    turns = agent["turns"]
    require(
        agent.get("decision", {}).get("policy") == compact_agent.VERSION
        and len(turns) <= 1 + runtime.ROUNDS
        and len(agent.get("focus", [])) == max(0, len(turns) - 1),
        "wrong policy or turn budget",
    )
    same(twenty.conditions(record), twenty.conditions(old.frozen["records"][k]))
    for loc in (data["location"], data["pure_location"]):
        require(len(loc["probes"]) <= runtime.autopilot.MAX_PROBES, "probe limit")
    for turn in turns:
        require(
            turn["sha256"] not in seen
            and turn["model"] == base.MODEL.pin
            and turn["version"] == old.frozen["session"]["version"]
            and 0 < turn["usage"]["completion_tokens"] <= runtime.LIMIT,
            "duplicate or invalid receipt",
        )
        seen.add(turn["sha256"])
    for arm in prior.ARMS:
        item = data["arms"][arm]
        decision = item["decision"]
        selected = item["selected"]
        chosen = item["attempts"][selected] if selected is not None else {}
        require(
            decision["policy"]
            == (compact_agent.VERSION if arm == "agent" else nineteen.policy.VERSION)
            and decision["status"] == item["status"]
            and (selected is not None) == (item["status"] == "public_pass")
            and decision["patch"] == chosen.get("patch")
            and decision["origin"] == chosen.get("origin"),
            "unpaired decision",
        )
        events = item["events"]
        incomplete = {
            i
            for i, r in enumerate(e for e in events if e["executed"])
            if r["error"] == "incomplete_execution"
        }
        same(events, decision_events.events(item, incomplete))
        same(decision["counts"], decision_events.counts(events))


def seal(old, plan, batch):
    validate(old, plan)
    require(
        batch.get("scope") == SCOPE
        and batch["plan"] == fingerprint(plan)
        and batch["profile"] == plan["profile"]
        and list(batch["records"]) == plan["cases"],
        "wrong supplement or cohort",
    )
    session = batch["session"]
    require(
        session["removed"] is True
        and session["exited"] is True
        and session["version"] == plan["version"]
        and session["arm"] == base.MODEL.arm,
        "incomplete model session",
    )
    seen = set()
    for key, rec in batch["records"].items():
        check_record(old, key, rec, seen)


async def run(roots, old, plan, folder, output):
    validate(old, plan)
    prerequisites(folder, old)
    output.mkdir()
    ledger = output / "ledger"
    ledger.mkdir()
    save_new(output / "plan.json", plan)
    profile = base.MODEL
    records = {}
    seen = set()
    client = runtime.transport(profile)
    async with client.session(profile.arm) as (complete, session):
        require(session["version"] == plan["version"], "model version drift")
        requester = runtime.autopilot.requester(client, profile.arm, complete)
        for t in base.tasks():
            k = t["id"]
            print(SCOPE, k, "starting", flush=True)
            stream = []

            def trace(text, driver, rows):
                result = runtime.ctx.spectrum(text, driver, rows)
                stream.append(dict(request=fingerprint([text, driver, rows]), result=result))
                return result

            async def ask(prompt):
                answer, error, turn = await requester(prompt)
                print(
                    k,
                    prompt["stage"],
                    turn["usage"]["completion_tokens"],
                    "tokens",
                    turn["elapsed_ms"],
                    "ms",
                    flush=True,
                )
                return answer, error, turn

            repo, ticket = base.public(t, roots, old.plan)
            audit, _ = await nineteen.pair(
                repo,
                ticket,
                ask,
                runtime.autopilot.engine.read,
                trace,
                runtime.call_search.bge._run,
                solver=compact_agent,
            )
            rec = records[k] = dict(audit=audit, stream=stream)
            save_new(ledger / (k + ".json"), rec)
            check_record(old, k, rec, seen)
            print(k, audit["arms"]["agent"]["status"], flush=True)
    batch = dict(
        scope=SCOPE,
        plan=fingerprint(plan),
        profile=plan["profile"],
        session=session,
        records=records,
    )
    seal(old, plan, batch)
    save_new(output / "frozen.json", batch)
    return fingerprint(batch)


async def replay(repo, ticket, record, seen, execute):
    data = record["audit"]
    client = runtime.transport(base.MODEL)
    turns = iter(data["arms"]["agent"]["turns"])
    proofs = iter(p for arm in prior.ARMS for p in data["arms"][arm].get("proofs", {}).values())
    stream = iter(record["stream"])

    async def ask(prompt):
        turn = next(turns, None)
        require(turn, "missing receipt")
        answer, error = client.verify(prompt, turn, base.MODEL.arm)
        return answer, error, turn

    def read(cite, text):
        evidence = next(proofs, None)
        require(evidence is not None, "missing read")
        return verify_read(cite, text, evidence, seen)

    def trace(text, driver, rows):
        entry = next(stream, None)
        require(
            entry and entry["request"] == fingerprint([text, driver, rows]),
            "changed public execution",
        )
        if execute:
            same(runtime.ctx.spectrum(text, driver, rows), entry["result"])
        return entry["result"]

    def encode(payload):
        receipt = data["location"]["search"]["encoder"]
        require(digest(payload) == receipt["input_sha256"], "encoder input drift")
        if execute:
            fresh = runtime.call_search.bge._run(payload)
            for name in ("input_sha256", "cosines", "vectors_sha256", "calls", "version"):
                same(fresh[name], receipt[name])
        return receipt

    audit, changes = await nineteen.pair(
        repo, ticket, ask, read, trace, encode, solver=compact_agent
    )
    require(all(not list(it) for it in (turns, proofs, stream)), "unconsumed evidence")
    same(audit, data)
    result = {}
    for arm, edits in changes.items():
        location = data["pure_location" if arm == "pure" else "location"]
        result[arm] = (
            None
            if edits is None
            else runtime.ctx.bundle(repo, location["probes"][location["choice"]], edits)
        )
    return result


def summarize(old, plan, batch, grades):
    seal(old, plan, batch)
    require(list(grades) == plan["cases"], "incomplete grades")
    rows = []
    for t in base.tasks():
        k = t["id"]
        audit = batch["records"][k]["audit"]
        # In recorded mode the grader only needs the presence of the chosen program.
        # It never executes a digest. The executable bytes are reconstructed by replay().
        selected = {a: audit["arms"][a]["decision"]["patch"] for a in prior.ARMS}
        same(grades[k], grade(t, old.plan["controls"][k], audit, selected, grades[k], base))
        for arm in prior.ARMS:
            a = audit["arms"][arm]
            g = grades[k]["arms"][arm]
            if arm != "agent":
                same(g, old.report["grades"][k]["arms"][arm])
            location = audit["pure_location" if arm == "pure" else "location"]
            rows.append(
                dict(
                    task=k,
                    arm=arm,
                    located=located(t, location),
                    public=a["status"] == "public_pass",
                    passed=g["status"] == "passed",
                    outcome=g["status"],
                    origin=g["origin"],
                    executions=a.get("runs", 0),
                    events=a["events"],
                )
            )
    metrics = prior.summarize(rows)
    metrics.update(
        execution_pct=round(100 * metrics["model_executions"] / metrics["edits"], 2)
        if metrics["edits"]
        else None,
        pass_pct=round(100 * metrics["independent"]["agent"] / metrics["tasks"], 2),
        not_executed=dict(
            Counter(
                e["error"]
                for row in rows
                if row["arm"] == "agent"
                for e in row["events"]
                if e["origin"] == "model" and e["round"] and not e["executed"]
            )
        ),
    )
    reference = eighteen_score.summarize(grades, batch)
    for field in ("tasks", "calls", "tokens", "model_ms", "direct", "fallback", "delta_pp"):
        same(metrics[field], reference[field])
    return dict(
        scope=SCOPE,
        seal=fingerprint(batch),
        grades=grades,
        metrics=metrics,
        rows=rows,
        paired={key: reference[key] for key in ("agent_only", "rules_only", "both", "neither")},
    )


async def score(roots, old, plan, batch, recorded=None, execute=False):
    seal(old, plan, batch)
    if recorded is not None:
        same(recorded, summarize(old, plan, batch, recorded["grades"]))
    programs = {}
    seen = set()
    for t in base.tasks():
        k = t["id"]
        repo, ticket = base.public(t, roots, old.plan)
        programs[k] = await replay(repo, ticket, batch["records"][k], seen, execute)
    grades = {}
    for t in base.tasks():
        k = t["id"]
        existing = None if recorded is None or execute else recorded["grades"][k]
        grades[k] = grade(
            t, old.plan["controls"][k], batch["records"][k]["audit"], programs[k], existing, base
        )
    result = summarize(old, plan, batch, grades)
    if recorded is not None:
        same(recorded, result)
    return result


def comparison(old, plan, batch, report, search):
    same(report, summarize(old, plan, batch, report["grades"]))
    return twenty_audit.paired_results(old, plan, batch, report, search, SCOPE)


def decision(old, primary, supplement, smoke):
    """Strict pre-registered criteria on integers. No best-of-two pooling or rounded thresholds."""
    before = primary["current"]
    after = supplement["current"]
    gains = twenty_audit.delta(old, after)
    paired = twenty_audit.delta(before, after)
    clean = [c["runtime"]["after"]["error_free"] for c in (primary, supplement)]
    require(
        all(
            type(n) is int and 0 <= n <= m["model_executions"]
            for n, m in zip(clean, (before, after), strict=True)
        ),
        "uncounted clean execution",
    )
    gates = dict(
        **gains["goals"],
        more_repairs=gains["success_delta_pp"] > 0,
        at_least_primary=paired["success_delta_pp"] >= 0,
        clean_rate=clean[1] * before["edits"] >= clean[0] * after["edits"],
        paired_smoke=smoke is True,
    )
    return dict(gates=gates, promote=all(gates.values()), against_primary=paired)
