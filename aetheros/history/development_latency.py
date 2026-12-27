"""Measure the same 12 public tasks with a cold, document-only and exact session index.

Only generator replies are replayed. Re-run the ranker, public probes, MCP reads,
patch rendering and container executions. No new model replies or private tests.
"""

from math import ceil
from pathlib import Path
from statistics import median
from time import monotonic_ns

from aetheros.workbench import (
    progress,
    resolution,
    recovery_agent,
    grounded_revision,
    local_execution,
)
from . import study_protocol as sp
from .admission import require, save_new
from .admit_runner import fingerprint
from .snapshot import digest
from .twenty import load

MODES = ("cold", "documents", "memory")
DURATIONS = ("index_ms", "probe_ms", "read_ms", "candidate_ms", "verify_ms")
TASKS = [f"E{i + 1:02d}" for i in range(12)]


def identity():
    return fingerprint([digest(Path(f).read_bytes()) for f in (__file__, progress.__file__)])


def fixed():
    data, plan, batch = [load(sp.EV / (name + ".json")) for name in ("public", "plan", "frozen")]
    sp.validate(data, plan)
    sp.validate_seal(data, plan, batch)
    require(plan["tasks"] == TASKS and data["scope"] == "development", "wrong cohort")
    return data, batch


async def playback(repo, ticket, record, index):
    arm = record["audit"]["arms"]["agent"]
    turns = iter(arm["turns"])
    profile = sp.eighteen.MODEL
    runtime = sp.study.runtime
    client = runtime.transport(profile)
    observed = {}
    times = {k: 0 for k in DURATIONS}
    calls = 0

    def elapsed(start):
        return (monotonic_ns() - start) // 1_000_000

    def timed(key, func, *args):
        start = monotonic_ns()
        result = func(*args)
        times[key] += elapsed(start)
        return result

    class Measure:
        def score(self, r, q):
            result = timed("index_ms", index.score, r, q)
            base = record["index"]
            require(
                all(result[k] == base[k] for k in ("profile", "query", "documents")), "index drift"
            )
            observed.update(
                misses=result["misses"],
                batches=result["batches"],
                cosine_delta=max(
                    abs(a - b) for a, b in zip(result["cosines"], base["cosines"], strict=True)
                ),
            )
            return result

    async def replay(prompt):
        nonlocal calls
        turn = next(turns, None)
        require(turn is not None, "additional model call")
        answer, error = timed("verify_ms", client.verify, prompt, turn, profile.arm)
        calls += 1
        return answer, error, turn

    def lookup(*args):
        return timed("read_ms", local_execution.read, *args)

    locating = True

    def trace(*args):
        return timed("probe_ms" if locating else "candidate_ms", runtime.ctx.spectrum, *args)

    def locate(*args):
        nonlocal locating
        point = resolution.locate(*args)
        locating = False
        return point

    start = monotonic_ns()
    _, audit, _ = await grounded_revision.decide(
        repo, ticket, replay, lookup, trace, Measure(), solver=recovery_agent, locator=locate
    )
    wall = elapsed(start)
    require(not list(turns) and audit["decision"] == arm["decision"], "different proposal")
    return dict(
        **times,
        **observed,
        wall_ms=wall,
        passes=calls,
        status=audit["status"],
        decision=fingerprint(audit["decision"]),
        source=identity(),
    )


def validate(record, mode, row):
    arm = record["audit"]["arms"]["agent"]
    require(
        row["source"] == identity()
        and row["decision"] == fingerprint(arm["decision"])
        and row["status"] == arm["status"]
        and row["passes"] == len(arm["turns"])
        and all(
            type(row[k]) is int and row[k] >= 0
            for k in (*DURATIONS, "wall_ms", "misses", "batches", "cosine_delta", "passes")
        )
        and row["wall_ms"] >= sum(row[k] for k in DURATIONS)
        and (row["misses"] > 0) == (mode == "cold")
        and (row["batches"] == 0) == (mode == "memory"),
        "invalid latency record",
    )


async def measure(roots, target):
    data, batch = fixed()
    target.mkdir(mode=0o700, exist_ok=True)
    for n, key in enumerate(TASKS):
        output = target / (key + ".json")
        rec = batch["records"][key]
        if output.exists():
            rows = load(output)
            for mode in MODES:
                validate(rec, mode, rows[mode])
            continue
        repo, ticket = sp.inputs(roots, data["tickets"][key])
        index = progress.SessionIndex()
        rows = {}
        for mode in MODES if n % 2 == 0 else ("cold", "memory", "documents"):
            if mode == "documents":
                index.results.clear()
            print(key, mode, "start", len(repo.index), flush=True)
            rows[mode] = row = await playback(repo, ticket, rec, index)
            validate(rec, mode, row)
            print(key, mode, "done", row["wall_ms"], row["status"], flush=True)
        save_new(output, {name: rows[name] for name in MODES})


def _stats(items):
    ordered = sorted(items)
    return dict(p50=median(ordered), p95=ordered[ceil(len(items) * 0.95) - 1], total=sum(ordered))


def summarize(batch, rows):
    require(
        list(rows) == TASKS == list(batch["records"])
        and all(set(r) == set(MODES) for r in rows.values()),
        "missing comparison",
    )
    costs = {}
    failed = {}
    for key, values in rows.items():
        rec = batch["records"][key]
        arm = rec["audit"]["arms"]["agent"]
        costs[key] = sum(t["elapsed_ms"] for t in arm["turns"])
        if not arm["decision"]["patch"]:
            failed[key] = arm["status"]
        for mode, row in values.items():
            validate(rec, mode, row)
    ready = [k for k in rows if k not in failed]
    metrics = {}
    for mode in MODES:

        def times(keys, add):
            return [rows[k][mode]["wall_ms"] + (costs[k] if add else 0) for k in keys]

        metrics[mode] = dict(
            elapsed=_stats(times(rows, False)),
            estimated=_stats(times(rows, True)),
            review=_stats(times(ready, False)),
            review_estimated=_stats(times(ready, True)),
            phases={name: _stats([r[mode][name] for r in rows.values()]) for name in DURATIONS},
        )

    def improvement(metric):
        t = metrics["cold"][metric]["p50"]
        return round((1 - metrics["memory"][metric]["p50"] / t) * 100, 2) if t else None

    return dict(
        n=len(rows),
        proposal=len(ready),
        failed=failed,
        archived_model_ms=costs,
        modes=metrics,
        replay_reduction_pct=improvement("review"),
        estimated_reduction_pct=improvement("review_estimated"),
    )
