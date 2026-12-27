"""Frozen development study. The serving path runs before any counterfactual or scoring."""

from dataclasses import asdict
import sys
from time import monotonic_ns

from aetheros.workbench import evidence_search as search, execution_context, resolution
from aetheros.workbench import vector_index as vectors
from . import eighteen as base, nineteen_audit as prior
from .admission import require, save_new
from .admit_runner import fingerprint
from .snapshot import digest
from .twenty import load

EV = base.EV.parent / "r4-21"
GUIDED = base.EV.parent / "r4-20/guided"
DEV = base.EV.parent / "r4-19/development.json"
SOURCES = (
    "aetheros/history/twentyone.py",
    "aetheros/history/twentyone_review.py",
    "aetheros/history/nineteen_audit.py",
    "aetheros/history/eighteen.py",
    "aetheros/history/fourteen_trace.py",
    "aetheros/history/search_v3.py",
    "aetheros/workbench/evidence_search.py",
    "aetheros/workbench/resolution.py",
    "aetheros/workbench/vector_index.py",
    "aetheros/workbench/call_search.py",
    "aetheros/workbench/repair_rules.py",
    "aetheros/workbench/execution_context.py",
    "aetheros/workbench/public_trace.py",
    "aetheros/workbench/local_repository.py",
    "aetheros/workbench/coedit.py",
    "aetheros/workbench/autopilot.py",
    "aetheros/testing/backend.py",
    "scripts/aetheros_twentyone.py",
    *vectors.WORKERS,
)


def ticket_id(key, controls):
    case, control = base.CASES[key], controls["controls"][key]

    def subset(values):
        return [values[i] for i in control["public"]]

    return fingerprint(
        dict(
            issue=case.issue,
            inputs=subset(case.rows),
            expected=subset(control["after"]),
            actual=subset(control["before"]),
            adapter=case.driver,
        )
    )


def register():
    controls = load(base.EV / "plan.json")
    dev = load(DEV)
    require(prior.development(controls) == dev, "not the fixed development set")
    tasks = [row["id"] for row in dev["cases"]]
    count = sum(row["public_count"] for row in dev["cases"])
    require(len(tasks) == 12 and count == 33, "wrong cohort")
    return dict(
        version=resolution.VERSION,
        scope="development_localization_only",
        tasks=tasks,
        tickets={key: ticket_id(key, controls) for key in tasks},
        public=count,
        generation_calls=0,
        development=fingerprint(dev),
        strategy=fingerprint(controls["strategy"]),
        legacy=digest((GUIDED / "frozen.json").read_bytes()),
        legacy_ranks=digest((GUIDED / "comparison.json").read_bytes()),
        protocol=digest((EV / "protocol.md").read_bytes()),
        routes=list(search.ROUTES),
        max_probes=search.MAX_PROBES,
        depth=search.DEPTH,
        index_profile=vectors.profile(),
        sources={s: digest((base.ROOT / s).read_bytes()) for s in SOURCES},
    )


def validate(plan):
    require(fingerprint(plan) == fingerprint(register()), "registration drift")


class _Probes:
    """Charge a logical probe to each arm and execute each distinct public request once."""

    def __init__(self, trace):
        self.trace = trace
        self.stream = {}
        self.calls = []
        self.durations = []

    def __call__(self, text, driver, rows):
        key = fingerprint([text, driver, rows])
        self.calls.append(key)
        if key not in self.stream:
            start = monotonic_ns()
            self.stream[key] = self.trace(text, driver, rows)
            self.durations.append((monotonic_ns() - start) // 1_000_000)
        return self.stream[key]

    def arm(self, point):
        route = point["search"]
        top = search.top(route)
        probes = [hit.get("skip") or hit.get("reject") or "matched" for hit in point["probes"]]
        calls, self.calls = self.calls, []
        return dict(
            order=route["order"],
            top=top,
            probes=probes,
            calls=calls,
            selected=top[point["choice"]] if point["choice"] is not None else None,
            reason=point["reason"],
            unseen=point["unseen_peers"],
            evidence=fingerprint(point["probes"]),
        )


def measure(repo, ticket, index, trace):
    """Accept only a parent repository and its public ticket, never a target or reference."""
    require(ticket.inputs and ticket.actual, "need observed public inputs")
    probes = _Probes(trace)
    captured = {}

    def record(data, routes, edges, ranking):
        captured.update(index=data, routes=routes, edges=edges, ranking=ranking)

    start = monotonic_ns()
    live = resolution.locate(repo, ticket, index, probes, record=record)
    served = monotonic_ns()
    full = probes.arm(live)
    arms = {}
    for name in search.ROUTES:
        if name == "full":
            arms[name] = full
            continue
        point = search.inspect(repo, ticket, captured["routes"][name], captured["edges"], probes)
        arms[name] = probes.arm(point)
    info = live["evidence"]
    timing = dict(
        index_ms=info["index_ms"],
        serving_ms=(served - start) // 1_000_000,
        total_ms=(monotonic_ns() - start) // 1_000_000,
        rank_us=captured["ranking"],
        probes_ms=probes.durations,
    )
    return dict(
        revision=repo.revision,
        ticket=fingerprint(asdict(ticket)),
        inputs=len(ticket.inputs),
        catalog=fingerprint([c for c, *_ in repo.index]),
        functions=len(repo.index),
        citations={
            str(i): repo.index[i][0] for i in sorted({i for a in arms.values() for i in a["top"]})
        },
        index=captured["index"],
        arms=arms,
        serving=fingerprint(live["probes"]),
        stream=[dict(key=k, result=v) for k, v in probes.stream.items()],
        timing=timing,
    )


class _RecordedIndex:
    def __init__(self, data):
        self.data = data

    def score(self, repo, issue):
        d = self.data
        namespace = fingerprint(vectors.profile())
        keys, docs = vectors.documents(repo, namespace)
        require(
            d["profile"] == namespace
            and d["query"] == digest(issue.encode())
            and d["documents"] == fingerprint(keys)
            and d["hits"] + d["misses"] == len(docs),
            "wrong query, projection or vector profile",
        )
        return d


def check_shape(row):
    t, d = row["timing"], row["index"]
    n = row["functions"]
    numbers = [
        t["index_ms"],
        t["serving_ms"],
        t["total_ms"],
        *t["probes_ms"],
        *t["rank_us"].values(),
        d["misses"],
        d["hits"],
        d["batches"],
        n,
        row["inputs"],
    ]
    require(
        all(type(x) is int and x >= 0 for x in numbers)
        and 0 < d["hits"] + d["misses"] <= n == len(d["cosines"])
        and d["batches"] == 1 + d["misses"] // vectors.CHUNK
        and d["profile"] == fingerprint(vectors.profile())
        and all(type(x) is int and abs(x) <= vectors.SCALE for x in d["cosines"])
        and t["index_ms"] <= t["serving_ms"] <= t["total_ms"]
        and t["index_ms"] + sum(t["probes_ms"]) <= t["total_ms"]
        and len(t["probes_ms"]) == len(row["stream"])
        and set(t["rank_us"]) == set(row["arms"]) == set(search.ROUTES)
        and row["serving"] == row["arms"]["full"]["evidence"],
        "invalid index, arm or timing receipt",
    )
    requests = [p["key"] for p in row["stream"]]
    order = ["full", *(n for n in search.ROUTES if n != "full")]
    calls = list(dict.fromkeys(k for name in order for k in row["arms"][name]["calls"]))
    require(requests == calls, "incomplete or unused probe")


def replay_case(repo, ticket, row):
    check_shape(row)
    tape = iter(row["stream"])

    def trace(text, driver, rows):
        probe = next(tape, None)
        require(
            probe and probe["key"] == fingerprint([text, driver, rows]),
            "probe request changed",
        )
        return probe["result"]

    try:
        fresh = measure(repo, ticket, _RecordedIndex(row["index"]), trace)
    except resolution.IndexUnavailable as exc:
        raise ValueError("cannot replay recorded index") from exc
    require(next(tape, None) is None, "unused probe")
    require(stable(fresh) == stable(row), "public replay drift")
    return len(row["stream"])


def stable(row):
    return fingerprint({k: v for k, v in row.items() if k != "timing"})


def seal(plan, records):
    validate(plan)
    require(list(records) == plan["tasks"], "incomplete or reordered development cohort")
    for t, row in zip(base.tasks(), records.values(), strict=True):
        check_shape(row)
        require(
            row["revision"] == t["parent"]
            and not row["index"]["misses"]
            and row["ticket"] == plan["tickets"][t["id"]]
            and row["index"]["query"] == digest(base.CASES[t["id"]].issue.encode()),
            "wrong public input, parent or cold document index",
        )
    require(sum(r["inputs"] for r in records.values()) == plan["public"], "wrong public count")
    return dict(
        scope=plan["scope"],
        plan=fingerprint(plan),
        records=records,
        receipts={k: fingerprint(v) for k, v in records.items()},
    )


def cohort(roots):
    controls = load(base.EV / "plan.json")
    for task in base.tasks():
        yield task["id"], *base.public(task, roots, controls)


def prepare(roots, cache):
    index = vectors.VectorIndex(path=cache)
    rows = {}
    for key, repo, ticket in cohort(roots):
        print("Preparing", key, file=sys.stderr, flush=True)
        start = monotonic_ns()
        result = index.score(repo, ticket.issue)
        rows[key] = dict(
            functions=len(repo.index),
            documents=result["documents"],
            hits=result["hits"],
            misses=result["misses"],
            batches=result["batches"],
            elapsed_ms=(monotonic_ns() - start) // 1_000_000,
        )
    return rows


def run(roots, plan, cache, folder):
    validate(plan)
    folder.mkdir()
    index = vectors.VectorIndex(path=cache)
    records = {}
    for key, repo, ticket in cohort(roots):
        print("Measuring", key, file=sys.stderr, flush=True)
        row = measure(repo, ticket, index, execution_context.spectrum)
        require(not row["index"]["misses"], "run prepare for the entire cohort first")
        replay_case(repo, ticket, row)
        save_new(folder / (key + ".json"), row)
        records[key] = row
    frozen = seal(plan, records)
    save_new(folder / "frozen.json", frozen)
    return dict(plan=frozen["plan"], batch=fingerprint(frozen))


def validate_seal(plan, frozen):
    require(fingerprint(seal(plan, frozen["records"])) == fingerprint(frozen), "seal changed")


def replay(roots, plan, frozen, cache=None):
    """No cache means local source replay. A cache additionally re-runs BGE and public probes."""
    validate_seal(plan, frozen)
    index = vectors.VectorIndex(path=cache) if cache is not None else None
    counts = {}
    for key, repo, ticket in cohort(roots):
        row = frozen["records"][key]
        counts[key] = replay_case(repo, ticket, row)
        if index is not None:
            print("Verifying", key, file=sys.stderr, flush=True)
            new = measure(repo, ticket, index, execution_context.spectrum)
            require(stable(new) == stable(row), f"{key} isolated execution changed")
    return dict(
        batch=fingerprint(frozen),
        mode="live" if index is not None else "recorded",
        probes=counts,
        tasks=len(counts),
        arms=len(search.ROUTES),
        public=plan["public"],
        generation_calls=0,
    )


def reference_id(location):
    """Preserve all decisions, integer scores and execution traces. Ignore elapsed time only."""
    search_record = location["search"]
    encoder = {k: v for k, v in search_record["encoder"].items() if k != "encode_ms"}
    return fingerprint(dict(location, search=dict(search_record, encoder=encoder)))


def reference_case(repo, ticket, archived, encode, trace):
    costs, calls = [], []

    def timed(fn, sink, *args):
        start = monotonic_ns()
        result = fn(*args)
        sink.append((monotonic_ns() - start) // 1_000_000)
        return result

    start = monotonic_ns()
    point = execution_context.locate(
        repo,
        ticket,
        lambda payload: timed(encode, costs, payload),
        lambda *args: timed(trace, calls, *args),
    )
    elapsed = (monotonic_ns() - start) // 1_000_000
    require(reference_id(point) == reference_id(archived), "legacy decision drift")
    return dict(
        decision=reference_id(point),
        elapsed_ms=elapsed,
        index_ms=sum(costs),
        calls=len(calls),
        probe_ms=sum(calls),
    )


def time_reference(roots, plan):
    validate(plan)
    old = load(GUIDED / "frozen.json")["records"]
    rows = {}
    for key, repo, ticket in cohort(roots):
        print("Timing legacy", key, file=sys.stderr, flush=True)
        rows[key] = reference_case(
            repo,
            ticket,
            old[key]["audit"]["location"],
            execution_context.call_search.bge._run,
            execution_context.spectrum,
        )
    return dict(plan=fingerprint(plan), rows=rows)


def check_reference(plan, data):
    old = load(GUIDED / "frozen.json")["records"]
    require(
        data["plan"] == fingerprint(plan) and list(data["rows"]) == plan["tasks"],
        "different reference cohort",
    )
    for key, row in data["rows"].items():
        loc = old[key]["audit"]["location"]
        require(
            row["decision"] == reference_id(loc)
            and row["calls"] == sum(p.get("skip") != "signature" for p in loc["probes"])
            and all(
                type(row[k]) is int and row[k] >= 0 for k in ("elapsed_ms", "index_ms", "probe_ms")
            )
            and row["elapsed_ms"] >= row["index_ms"] + row["probe_ms"],
            "invalid reference timing",
        )
    return {
        k: sum(r[k] for r in data["rows"].values())
        for k in ("elapsed_ms", "index_ms", "probe_ms", "calls")
    }
