"""Paired generation and strict receipt replay. No task answers or grading here."""

from contextlib import AsyncExitStack
import re
from time import monotonic_ns

from aetheros.workbench import (
    decision_events,
    evidence_search,
    grounded_revision as policy,
    guided_agent,
    local_execution,
    long_agent as runtime,
    recovery_agent,
    resolution,
)
from . import eighteen, twentyone
from .admission import require
from .admit_runner import fingerprint
from .fifteen_score import verify_read
from .fourteen_score import same

CONTROLS = ("pure", "rules")
DEV = ("original", "guided", "agent")
POLICIES = {"original": None, "guided": guided_agent, "agent": recovery_agent}
VERSION = "0.13.4"


def validate_recovery(arm):
    """An executed failure must precede the winning model edit in this very run."""
    correction = arm.get("correction")
    if correction is None:
        require(not arm["turns"], "missing execution accounting")
        return
    require(correction["repository"] is None, "workbench retry in evaluation")
    records = correction["records"]
    events = [
        e
        for e in arm["events"]
        if e["origin"] == "model" and e["executed"] and e["error"] != "incomplete_execution"
    ]
    trials = [t for t in arm["attempts"] if t["origin"] == "model"]
    require(len(records) == len(events) == len(trials), "incomplete recovery attribution")
    last = None
    signatures = set()
    for step, event, t in zip(records, events, trials, strict=True):
        index = event["round"]
        require(
            step["round"] == index
            and step["request"] == event["request"]
            and step["patch"] == event["patch"] == t["patch"]
            and step["trace"] == fingerprint(t["events"])
            and step["edit"] == fingerprint(t["edits"])
            and step["broken"] == t["failed"]
            and step["regressed"] == t["regressed"]
            and step["uses"] == last == arm["focus"][index - 1]["uses"]
            and step["syntax"] not in signatures
            and step["batch"] == records[0]["batch"]
            and re.fullmatch("[a-f0-9]{64}", str(step["receipt"])),
            "unbound recovery",
        )
        signatures.add(step["syntax"])
        last = step["receipt"]
    if arm["decision"]["origin"] == "model":
        require(
            records
            and not records[-1]["broken"]
            and all(s["broken"] for s in records[:-1])
            and records[-1]["patch"] == arm["decision"]["patch"],
            "model result mismatch",
        )
        outcome = "corrected_public" if len(records) > 1 else "first_pass"
    elif arm["decision"]["origin"]:
        outcome = "rules_public"
    else:
        require(
            correction["outcome"] in {"no_progress", "budget_exhausted", "unsupported"},
            "invalid stop reason",
        )
        return
    require(correction["outcome"] == outcome, "incorrect attribution")


def verify_arm(name, arm):
    solver = POLICIES.get(name)
    decision = arm["decision"]
    selected = arm["selected"]
    chosen = arm["attempts"][selected] if selected is not None else {}
    require(
        decision["policy"] == (solver.VERSION if solver else policy.VERSION)
        and decision["status"] == arm["status"]
        and (selected is not None) == (arm["status"] == "public_pass")
        and decision["patch"] == chosen.get("patch")
        and decision["origin"] == chosen.get("origin")
        and (name not in CONTROLS or not arm["turns"]),
        "mismatched arm",
    )
    events = arm["events"]
    incomplete = {
        i
        for i, e in enumerate(row for row in events if row["executed"])
        if e["error"] == "incomplete_execution"
    }
    same(events, decision_events.events(arm, incomplete))
    same(decision["counts"], decision_events.counts(events))
    if name == "agent":
        validate_recovery(arm)


async def pair(repo, ticket, models, index, trace, read, ask, timing=None):
    """All groups receive the same ticket. Deduplicate only identical public executions."""
    require(
        ticket.inputs and ticket.actual and tuple(models) in (("agent",), ("guided", "agent"), DEV),
        "invalid study conditions",
    )
    observed = {}
    capture = {}

    def shared(text, driver, rows):
        key = fingerprint([text, driver, rows])
        if key not in observed:
            observed[key] = trace(text, driver, rows)
        return observed[key]

    def record(data, routes, edges, ranking):
        capture.update(data=data, lexical=routes["lexical"], edges=edges)

    full = resolution.locate(repo, ticket, index, shared, record=record)
    for key in ("index_ms", "ranking_ms", "probe_ms"):
        value = full["evidence"].pop(key)
        if timing is not None:
            timing[key] = value
    pure = evidence_search.inspect(repo, ticket, capture["lexical"], capture["edges"], shared)
    arms, programs = {}, {}
    for name in (*CONTROLS, *models):
        location = pure if name == "pure" else full

        async def issue(prompt, arm=name):
            return await ask(arm, prompt)

        start = monotonic_ns()
        _, result, changes = await policy.decide(
            repo,
            ticket,
            issue if name in models else None,
            read,
            shared,
            None,
            solver=POLICIES.get(name),
            locator=lambda *args, loc=location: loc,
        )
        if timing is not None:
            timing[name] = (monotonic_ns() - start) // 1_000_000
        verify_arm(name, result)
        arms[name] = result
        programs[name] = (
            None
            if changes is None
            else runtime.ctx.bundle(repo, location["probes"][location["choice"]], changes)
        )
    require(
        len({a["decision"]["input_sha256"] for a in arms.values()}) == 1
        and len({a["decision"]["location_sha256"] for n, a in arms.items() if n != "pure"}) == 1,
        "unpaired conditions",
    )
    data = dict(
        audit=dict(pure_location=pure, location=full, arms=arms),
        index=capture["data"],
        stream=[dict(request=k, result=v) for k, v in observed.items()],
    )
    return data, programs


async def live(repo, ticket, models, index, claim):
    profile = eighteen.MODEL
    client = runtime.transport(profile)
    session = None
    call = None
    turns = []
    timing = {}
    start = monotonic_ns()
    async with AsyncExitStack() as stack:

        async def ask(arm, prompt):
            nonlocal session, call
            if call is None:
                complete, session = await stack.enter_async_context(client.session(profile.arm))
                require(session["version"] == VERSION, "unexpected runtime")
                call = runtime.autopilot.requester(client, profile.arm, complete)
            claim.start(arm, prompt)
            answer, error, turn = await call(prompt)
            claim.received(turn)
            turns.append(turn)
            print(
                arm,
                prompt["stage"],
                turn["usage"]["completion_tokens"],
                turn["elapsed_ms"],
                flush=True,
            )
            return answer, error, turn

        record, _ = await pair(
            repo, ticket, models, index, runtime.ctx.spectrum, local_execution.read, ask, timing
        )
    require(not session or session["removed"] and session["exited"], "pending local session")
    timing["total_ms"] = (monotonic_ns() - start) // 1_000_000
    record.update(timing=timing, session=session)
    validate(record, models, set())
    claim.seal(record, turns)
    return record


def validate(record, models, seen):
    audit = record["audit"]
    require(list(audit["arms"]) == [*CONTROLS, *models], "missing group")
    require(
        all(
            len(audit[key]["probes"]) <= runtime.autopilot.MAX_PROBES
            for key in ("location", "pure_location")
        ),
        "probe budget",
    )
    for name, arm in audit["arms"].items():
        verify_arm(name, arm)
    turns = [t for name in models for t in audit["arms"][name]["turns"]]
    session = record["session"]
    require(bool(turns) == bool(session), "missing session")
    if session:
        require(
            session["arm"] == eighteen.MODEL.arm
            and session["version"] == VERSION
            and session["removed"]
            and session["exited"]
            and session["session_sha256"] not in seen,
            "session drift",
        )
        seen.add(session["session_sha256"])
    for t in turns:
        require(
            t["version"] == VERSION
            and t["model"] == eighteen.MODEL.pin
            and t["sha256"] not in seen
            and 0 < t["usage"]["completion_tokens"] <= runtime.LIMIT,
            "receipt mismatch",
        )
        seen.add(t["sha256"])
    require(all(type(ms) is int and ms >= 0 for ms in record["timing"].values()), "timing")


async def replay(repo, ticket, record, models, seen, execute=False, index=None):
    arms = record["audit"]["arms"]
    turns = iter((arm, turn) for arm in models for turn in arms[arm]["turns"])
    reads = iter(
        proof for arm in (*CONTROLS, *models) for proof in arms[arm].get("proofs", {}).values()
    )
    stream = iter(record["stream"])
    client = runtime.transport(eighteen.MODEL)

    async def ask(arm, prompt):
        expected, turn = next(turns, (None, None))
        require(expected == arm and turn, "missing or swapped response")
        answer, error = client.verify(prompt, turn, eighteen.MODEL.arm)
        return answer, error, turn

    def read(cite, text):
        evidence = next(reads, None)
        require(evidence is not None, "missing read")
        return verify_read(cite, text, evidence, seen)

    def trace(text, driver, rows):
        entry = next(stream, None)
        require(
            entry and entry["request"] == fingerprint([text, driver, rows]), "public request drift"
        )
        if execute:
            same(runtime.ctx.spectrum(text, driver, rows), entry["result"])
        return entry["result"]

    if index is not None:
        fresh = index.score(repo, ticket.issue)
        for field in ("profile", "query", "documents", "cosines"):
            same(fresh[field], record["index"][field])
    replayed, programs = await pair(
        repo, ticket, models, twentyone._RecordedIndex(record["index"]), trace, read, ask
    )
    require(all(not list(it) for it in (turns, reads, stream)), "unused evidence")
    same(replayed, {k: v for k, v in record.items() if k not in {"timing", "session"}})
    return programs
