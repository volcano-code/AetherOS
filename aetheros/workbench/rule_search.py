"""Serve the pre-registered A and B control paths without a generative model session."""

from dataclasses import asdict
import re
from time import monotonic_ns

from aetheros.approvals import ApprovalError
from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint
from . import (
    auto_jobs,
    evidence_search,
    grounded_revision,
    live_resolution,
    native_jobs,
)

VERSION = grounded_revision.VERSION
ROUTES = ("lexical", "rules")


def descriptor():
    return dict(
        grounded_revision.descriptor(), routes=list(ROUTES), diagnostics=0, edits=0, output_tokens=0
    )


def supported(ticket):
    return bool(
        ticket.inputs
        and ticket.actual
        and fingerprint(ticket.actual) != fingerprint(ticket.expected)
    )


def reserve(repo, issue, body, jobs, registry, contracts):
    ident, route = body["id"], body["action"]
    if not re.fullmatch("[a-f0-9]{32}", ident) or route not in ROUTES:
        raise ApprovalError("invalid_project_request", 400)
    if ident in jobs:
        raise ApprovalError("duplicate_request", 409)
    examples = body["examples"]
    if not supported(auto_jobs.ticket(issue, examples)):
        raise ApprovalError("invalid_examples", 400)
    job = dict(
        id=ident,
        repo=repo.key,
        revision=repo.revision,
        issue=issue,
        citation=dict(symbol="自主定位"),
        status="generating",
        attempts=[],
        round=1,
        model=route,
        rules_only=True,
        linked=True,
        guided=True,
        resolve=True,
        expression=True,
        auto=True,
        examples=examples,
        public_examples=examples,
    )
    if repo.key in contracts:
        pin = contracts[repo.key].binding
        job.update(contract=pin, native_binding=pin, test_problem=None)
    else:
        native_jobs.attach(registry, job)
    return job


def _lexical(repo, ticket, trace):
    start = monotonic_ns()
    # The lexical arm is independent of dense scores. Use the frozen ranker and its
    # call graph for public probes without computing a single document embedding.
    routes, edges = evidence_search.ranks(repo, ticket.issue, [0] * len(repo.index))
    route = routes["lexical"]
    ranked = monotonic_ns()
    point = evidence_search.inspect(repo, ticket, route, edges, trace)
    point["evidence"] = dict(
        functions=len(repo.index),
        routes=dict(lexical=len(route["order"])),
        model=None,
        hits=0,
        misses=0,
        batches=0,
        index_ms=0,
        ranking_ms=(ranked - start) // 1_000_000,
        probe_ms=(monotonic_ns() - ranked) // 1_000_000,
        input_sha256=fingerprint([repo.key, asdict(ticket)]),
    )
    return point


async def generate(repo, ticket, *, route, vectors, effect=None):
    require(route in ROUTES and supported(ticket), "expected a reproduced failure")
    lexical = _lexical if route == "lexical" else None
    return await live_resolution.Search(vectors, effect, lexical).decide(repo, ticket)
