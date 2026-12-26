"""Prospective paired evaluation. R4-18 replay stays on its byte-pinned implementation."""

from aetheros.workbench import grounded_revision as policy
from aetheros.workbench import long_agent

from . import eighteen as baseline
from .admission import require
from .admit_runner import fingerprint
from .fifteen_score import verify_read
from .fourteen_score import same


async def pair(repo, ticket, ask, read, trace, encode, *, solver=None, locator=None):
    """Cache identical public probes within one task, count logical runs per arm."""
    traced, encoded = {}, {}

    def shared(text, driver, rows):
        key = fingerprint([text, driver, rows])
        if key not in traced:
            traced[key] = trace(text, driver, rows)
        return traced[key]

    def dense(payload):
        if payload not in encoded:
            encoded[payload] = encode(payload)
        return encoded[payload]

    arms, changes, locations = {}, {}, {}
    for arm, model, encoder in (
        ("pure", None, long_agent.grammar.lexical),
        ("rules", None, dense),
        ("agent", ask, dense),
    ):
        locations[arm], arms[arm], changes[arm] = await policy.decide(
            repo,
            ticket,
            model,
            read,
            shared,
            encoder,
            solver=solver if arm == "agent" else None,
            locator=locator,
        )
    require(locations["rules"] == locations["agent"], "unpaired location")
    return dict(pure_location=locations["pure"], location=locations["agent"], arms=arms), changes


async def evaluate(repo, ticket, profile, root=None, *, solver=None):
    """Same public inputs and lazy model lifecycle as the workbench, with two controls."""
    async with policy.local_model(profile, root) as ask:
        return await pair(
            repo,
            ticket,
            ask,
            long_agent.autopilot.engine.read,
            long_agent.ctx.spectrum,
            long_agent.call_search.bge._run,
            solver=solver,
        )


async def replay_case(repo, ticket, record, version, seen):
    """Check the new paired path against the *same* old responses, not just its totals."""
    expected = record["audit"]
    client = long_agent.transport(baseline.MODEL)
    turns = iter(expected["arms"]["agent"]["turns"])
    proofs = iter(
        parts
        for arm in ("pure", "rules", "agent")
        for parts in expected["arms"][arm].get("proofs", {}).values()
    )
    # R4-18 located both arms before solving either. Only identical requests may be reordered.
    stream = {x["request"]: x["result"] for x in record["stream"]}
    require(len(stream) == len(record["stream"]), "duplicate public trace")

    async def ask(prompt):
        turn = next(turns, None)
        require(turn and turn["version"] == version, "missing or unpaired turn")
        answer, error = client.verify(prompt, turn, baseline.MODEL.arm)
        return answer, error, turn

    def read(cite, text):
        parts = next(proofs, None)
        require(parts is not None, "missing MCP proof")
        return verify_read(cite, text, parts, seen)

    def trace(text, driver, rows):
        key = fingerprint([text, driver, rows])
        require(key in stream, "changed execution request")
        return stream.pop(key)

    def encode(payload):
        return expected["location"]["search"]["encoder"]

    actual, _ = await pair(repo, ticket, ask, read, trace, encode)
    require(not stream and not list(turns) and not list(proofs), "unconsumed public evidence")
    decision = actual["arms"]["agent"]["decision"]
    for result in actual["arms"].values():
        for key in ("alias_grounded", "events", "decision"):
            result.pop(key)
    same(actual, expected)
    return decision


async def replay(roots, plan, frozen):
    """Replay public decisions only. The sealed grades are checked independently by recount."""
    seen = set()
    decisions = {}
    for t in baseline.tasks():
        repo, ticket = baseline.public(t, roots, plan)
        k = t["id"]
        decisions[k] = await replay_case(
            repo, ticket, frozen["records"][k], frozen["session"]["version"], seen
        )
    return dict(scope="development_replay", batch=fingerprint(frozen), decisions=decisions)
