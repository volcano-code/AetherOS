"""R4-21. Share the evidence-first locator across preview, editable jobs and evaluation."""

from dataclasses import asdict
import sqlite3
from time import monotonic_ns

from aetheros.history.admit_runner import fingerprint
from . import evidence_search, execution_context, grounded_revision, guided_agent, local_execution

VERSION = "R4-21"


class IndexUnavailable(RuntimeError):
    """Only non-sensitive index failure categories cross the job boundary."""


def descriptor():
    return dict(guided_agent.descriptor(), version=VERSION, editor=guided_agent.VERSION)


def locate(repo, ticket, vectors, trace=None, *, record=None):
    start = monotonic_ns()
    try:
        result = vectors.score(repo, ticket.issue)
    except FileNotFoundError as exc:
        raise IndexUnavailable("encoder_missing") from exc
    except TimeoutError as exc:
        raise IndexUnavailable("encoder_timeout") from exc
    except (sqlite3.Error, ValueError) as exc:
        raise IndexUnavailable("index_invalid") from exc
    except OSError as exc:
        raise IndexUnavailable("encoder_unavailable") from exc
    encoded = monotonic_ns()
    scores = result["cosines"]
    elapsed = {} if record is not None else None
    routes, links = evidence_search.ranks(repo, ticket.issue, scores, elapsed=elapsed)
    route = routes["full"]
    ranked = monotonic_ns()
    point = evidence_search.inspect(repo, ticket, route, links, trace or execution_context.spectrum)
    point["search"] = dict(route, encoder=dict(cosines=[scores[i] for i in route["order"]]))
    point["evidence"] = dict(
        functions=len(repo.index),
        routes={k: len(v["order"]) for k, v in routes.items()},
        documents=result["documents"],
        model=result["profile"],
        hits=result["hits"],
        misses=result["misses"],
        batches=result["batches"],
        index_ms=(encoded - start) // 1_000_000,
        ranking_ms=(ranked - encoded) // 1_000_000,
        probe_ms=(monotonic_ns() - ranked) // 1_000_000,
        input_sha256=fingerprint([repo.key, asdict(ticket)]),
    )
    if record is not None:
        # Observe the exact serving pass after selection. No addresses or labels are supplied.
        record(result, routes, links, elapsed)
    return point


def summary(point):
    options = []
    for n, row in enumerate(point["probes"]):
        cite = row["sites"]["A"]
        options.append(
            dict(
                path=cite["path"],
                symbol=cite["symbol"],
                start=cite["start"],
                selected=n == point["choice"],
                observed="observations" in row,
                result=row.get("skip")
                or row.get("reject")
                or ("matched" if row.get("matched") else "static"),
            )
        )
    return dict(
        point["evidence"],
        reason=point["reason"],
        matched=sum(r.get("matched", False) for r in point["probes"]),
        unseen_peers=point["unseen_peers"],
        candidates=options,
    )


def preview(job, repo, ticket, vectors):
    point = locate(repo, ticket, vectors)
    if point["choice"] is not None:
        job["citation"] = point["probes"][point["choice"]]["sites"]["A"]
        status = "located" if ticket.inputs else "static_only"
    else:
        status = point["reason"]
    receipt = fingerprint(point)
    job["attempts"].append(
        dict(
            receipt=receipt,
            summary=dict(status=status, probes=len(point["probes"]), resolution=summary(point)),
            error=status if point["choice"] is None else None,
        )
    )
    job.update(status=status, binding=fingerprint([job["id"], receipt]))


class Policy:
    VERSION = VERSION
    solve = staticmethod(guided_agent.solve)


async def generate(repo, ticket, profile, root=None, *, vectors):
    async with grounded_revision.local_model(profile, root) as ask:
        return await grounded_revision.decide(
            repo,
            ticket,
            ask,
            local_execution.read,
            execution_context.spectrum,
            vectors,
            solver=Policy,
            locator=locate,
        )
