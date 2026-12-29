"""R5-02 registration and generation. Only immutable parents and public inputs enter here."""

from collections import Counter
from dataclasses import asdict
import json

from aetheros.workbench import (
    atomic_agent,
    atomic_edit,
    autopilot,
    evidence_search,
    execution_context,
    grounded_revision,
    long_agent,
    reliable_agent,
    resolution,
    vector_index,
)
from . import atomic_study as base
from .admission import require
from .admit_runner import fingerprint
from .fourteen_score import same
from .snapshot import digest

EV = base.EV.parent / "r5-02"
BASELINE = "beb5f6bb5d212a4a18ed8df4ff0c86d8a37187f9"
EXCLUSIONS = "cd5d9ea925c7299917aa73c25a16f88e3163be1636d7e08dc26adc3a4b259758"
MODEL = base.eighteen.MODEL
read = base.twenty.load
ARMS = {"baseline": atomic_agent, "reliable": reliable_agent}
VERSION = "0.13.4"
EXTRA = (
    "history/reliable_study",
    "history/reliable_score",
    "history/blind_score",
    "history/thirteen_oracle",
    "history/nineteen_pool",
    "history/seventeen_score",
    "workbench/reliable_edit",
    "workbench/reliable_operand",
    "workbench/reliable_agent",
    "workbench/focus_edit",
    "workbench/resolution",
    "workbench/execution_context",
    "workbench/atomic_jobs",
)


def write(path, value):
    with path.open("x", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        f.write("\n")


def policy():
    previous = base.plan()
    same(previous, read(base.EV / "plan.json"))
    source = previous["source"].copy()
    for key in ["aetheros/" + path + ".py" for path in EXTRA] + [
        "scripts/aetheros_reliable.py",
        "docs/evidence/r5-02/protocol.md",
    ]:
        source[key] = digest((base.eighteen.ROOT / key).read_bytes())
    client = long_agent.transport(MODEL)
    require(atomic_agent.ROUNDS == reliable_agent.ROUNDS, "different request caps")
    return dict(
        policy=reliable_agent.VERSION,
        baseline=BASELINE,
        exclusions=EXCLUSIONS,
        source=source,
        model=asdict(MODEL),
        runtime=VERSION,
        options=client.OPTIONS,
        index=fingerprint(vector_index.profile()),
        locator=resolution.VERSION,
        rounds=reliable_agent.ROUNDS,
        roles=list(reliable_agent.ROLES),
        probes=autopilot.MAX_PROBES,
        target=dict(
            metric="complete public executions / all physical edit requests", threshold=0.60
        ),
        stop="first public pass, inconclusive execution or request cap",
        retries=0,
        rule_fallback=False,
    )


def register(public, scope):
    base.protocol.check_tickets(public)
    require(scope in ("dev", "blind") and public["scope"] == "blind", "invalid scope")
    tasks = public["tickets"]
    if scope == "dev":
        require(fingerprint(public) == base.PUBLIC, "development drift")
    else:
        prior = base.inputs()[0]
        old = prior["tickets"].values()
        require(
            10 <= len(tasks) <= 24
            and len(Counter(t["repo"] for t in tasks.values())) >= 3
            and public["commitment"] != prior["commitment"]
            and not ({t["parent"] for t in tasks.values()} & {t["parent"] for t in old})
            and not ({t["issue"] for t in tasks.values()} & {t["issue"] for t in old}),
            "new, disjoint, cross-repository tasks required",
        )
    order = {
        k: (["reliable"] if scope == "dev" else list(ARMS)[:: (-1 if i % 2 else 1)])
        for i, k in enumerate(tasks)
    }
    return dict(
        scope=scope,
        policy=fingerprint(policy()),
        public=fingerprint(public),
        tasks=list(tasks),
        locations=base.LOCATION if scope == "dev" else "issue + public reproducer",
        order=order,
    )


def resume(folder, key, registration):
    path = folder / (key + ".json")
    started = folder / (key + ".started")
    if not path.exists():
        with started.open("x") as out:
            out.write(registration)
        return None
    value = read(path)
    require(
        started.read_text() == registration
        and value["key"] == key
        and (folder / (key + ".sealed")).read_text() == fingerprint(value),
        "unsealed or changed slot",
    )
    return value


def finish(folder, key, row):
    write(folder / (key + ".json"), row)
    with (folder / (key + ".sealed")).open("x") as out:
        out.write(fingerprint(row))


def check_seal(plan, batch):
    require(
        set(batch) == {"registration", "records", "seal"}
        and fingerprint(plan) == batch["registration"]
        and plan["tasks"] == list(batch["records"])
        and all(r["key"] == k for k, r in batch["records"].items())
        and fingerprint(batch["records"]) == batch["seal"],
        "different or incomplete generation",
    )


class Witness:
    """Bind each response to its complete request, including the driver and row order."""

    def __init__(self, trace, prior=None):
        self.trace = trace
        self.prior = prior
        self.calls = []

    def __call__(self, code, driver, rows):
        key = fingerprint([code, driver, rows])
        if self.prior is not None:
            n = len(self.calls)
            require(n < len(self.prior) and key == self.prior[n]["request"], "unmatched probe")
        result = (
            self.trace(code, driver, rows) if self.trace is not None else self.prior[n]["observed"]
        )
        self.calls.append(dict(request=key, observed=result))
        if self.prior is not None:
            same(self.calls[-1], self.prior[n])
        return result

    def close(self):
        if self.prior is not None:
            same(self.calls, self.prior)
        return self.calls


def locate(repo, ticket, vectors, trace, recorded=None):
    """Use the workbench ranker once. Keep the vector receipt for weight-free replay."""
    if recorded is None:
        captured = []
        point = resolution.locate(
            repo, ticket, vectors, trace, record=lambda result, *rest: captured.append(result)
        )
        (encoded,) = captured
        # Ranking and probes have deterministic inputs. Wall clocks do not.
        point.pop("evidence")
    else:
        encoded = recorded
        if vectors is not None:
            fresh = vectors.score(repo, ticket.issue)
            for field in ("profile", "documents", "query", "cosines"):
                same(encoded[field], fresh[field])
        require(
            encoded["query"] == digest(ticket.issue.encode())
            and encoded["profile"] == fingerprint(vector_index.profile())
            and len(encoded["cosines"]) == len(repo.index),
            "different vector input",
        )
        scores = encoded["cosines"]
        routes, links = evidence_search.ranks(repo, ticket.issue, scores)
        route = routes["full"]
        point = evidence_search.inspect(repo, ticket, route, links, trace)
        point["search"] = dict(route, encoder=dict(cosines=[scores[i] for i in route["order"]]))
    require(len(point["probes"]) <= autopilot.MAX_PROBES, "localization budget")
    return point, encoded


async def decide(name, repo, ticket, point, ask, trace):
    if point["choice"] is None:
        return dict(attempts=[], program=None), None
    hit = point["probes"][point["choice"]]
    ticket = grounded_revision.ground(ticket, hit)
    rows, proposal = await ARMS[name].solve(repo, ticket, hit, ask, trace=trace)
    if name == "baseline":
        # Recalculate only the portable syntax receipt, never the model decision.
        # Python 3.13 otherwise omits empty fields in this legacy digest.
        sources = atomic_edit.sources(repo, hit["sites"])
        for row in rows:
            if "syntax" in row:
                changes = atomic_agent.normalize(
                    sources, json.loads(row["turn"]["response"])["edits"]
                )
                code, _, patch = atomic_edit.render(repo, hit["sites"], changes)
                require(fingerprint(patch) == row["patch"], "different baseline program")
                row["syntax"] = reliable_agent._syntax(code)
    program = execution_context.bundle(repo, hit, proposal["code"]) if proposal else None
    return dict(attempts=rows, program=digest(program.encode()) if program else None), program


def schedule(data, plan):
    same(policy(), read(EV / "policy.json"))
    same(register(data, plan["scope"]), plan)
    if plan["scope"] == "dev":
        prior = base.inputs()[1]["records"]
        return {k: r["audit"]["location"] for k, r in prior.items()}
    return {}


async def generate(data, plan, roots, folder):
    fixed = schedule(data, plan)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    client = long_agent.transport(MODEL)
    client._mounts(MODEL.arm)
    vectors = vector_index.VectorIndex(path=folder / "vectors.sqlite") if not fixed else None
    records = {}
    for key, item in data["tickets"].items():
        check = resume(folder, key, fingerprint(plan))
        if check is not None:
            records[key] = check
            continue
        print(key, "start", flush=True)
        repo, ticket = base.protocol.inputs(roots, item)
        trace = Witness(execution_context.spectrum)
        point, encoded = (fixed[key], None) if fixed else locate(repo, ticket, vectors, trace)
        record = dict(
            key=key,
            ticket=fingerprint(item),
            location=point,
            encoder=encoded,
            arms={},
            session=None,
        )
        if point["choice"] is None:
            for name in plan["order"][key]:
                record["arms"][name] = dict(attempts=[], program=None)
        else:
            async with client.session(MODEL.arm) as (complete, session):
                require(session["version"] == VERSION, "runtime drift")
                model = autopilot.requester(client, MODEL.arm, complete)

                async def ask(prompt):
                    answer, error, turn = await model(prompt)
                    require(turn["version"] == VERSION, "runtime drift")
                    print(
                        key,
                        name,
                        prompt["stage"],
                        turn["usage"]["total_tokens"],
                        turn["elapsed_ms"],
                        flush=True,
                    )
                    return answer, error, turn

                for name in plan["order"][key]:
                    result, _ = await decide(name, repo, ticket, point, ask, trace)
                    record["arms"][name] = result
            require(session["removed"] and session["exited"], "unconfirmed session")
            record["session"] = session
        record["calls"] = trace.close()
        finish(folder, key, record)
        records[key] = record
        print(key, "sealed", flush=True)
    batch = dict(registration=fingerprint(plan), records=records, seal=fingerprint(records))
    check_seal(plan, batch)
    write(folder / "frozen.json", batch)
