"""Host side only: recover candidate orders, validate citations and score frozen pairs."""

from collections import defaultdict
from hashlib import sha256
import json
import re
from time import perf_counter_ns

from aetheros.retrieval.v2.corpus import VARIANTS, decode, requests, require
from aetheros.retrieval.v2.rank import Ranker
from aetheros.retrieval.v2.scoring import score, summarize
from scripts import aetheros_retrieval_split as split
from scripts.ci import paired_bge as bge, paired_worker as worker


def development():
    """This experiment has no private-file switch, including during replay."""
    lock = split.check("check")["commitment"]
    raw = split._public(split.DEV)
    require(sha256(raw).hexdigest() == lock["development_sha256"])
    return decode(raw, "development")


def payload(families):
    projected = [q for family in families for q in requests(family)]
    return json.dumps(projected, ensure_ascii=False, separators=(",", ":")).encode()


def _positive(n):
    return type(n) is int and 0 < n < 2**63


def percentiles(values):
    ordered = sorted(values)
    require(all(map(_positive, ordered)))
    n = len(ordered)
    return {"count": n, **{f"p{q}": ordered[(n*q-1)//100] / 1000 if n else None for q in (50, 95)}}


def _check_trial(raw, families, dense, strategies):
    require(set(raw) == {"indices", "slots", "peak_bytes", "model", "vectors", "machine", "python"})
    require(_positive(raw["peak_bytes"]) and re.fullmatch(r"[\d.]+", raw["python"])
            and re.fullmatch(r"\w+", raw["machine"]))
    require(type(raw["indices"]) is list and len(raw["indices"]) == len(families))
    for row in raw["indices"]:
        fields = {"lexical", "dense"} if dense else {"lexical"}
        if "failure" in row:
            require(dense and row["failure"] in ("timeout", "error"))
            fields.add("failure")
        require(set(row) == fields and all(_positive(row[k]) for k in fields - {"failure"}))
    require(type(raw["slots"]) is list and len(raw["slots"]) == len(families) * len(VARIANTS))
    query_calls = 0
    for i, row in enumerate(raw["slots"]):
        failure = raw["indices"][i // len(VARIANTS)].get("failure")
        require(set(row) == set(strategies))
        for method, slot in row.items():
            require(set(slot) == {"status", "ns", "digest"})
            if failure and method in ("D", "H", "P", "E"):
                require(slot == {"status": failure, "ns": [], "digest": None})
                continue
            ns = slot["ns"]
            require(type(ns) is list and 0 < len(ns) <= worker.WARM_ROUNDS + 1 and all(map(_positive, ns)))
            if slot["status"] == "ok":
                require(len(ns) == worker.WARM_ROUNDS + 1)
            else:
                require(slot["status"] in ("error", "timeout") and slot["digest"] is None)
            if method in ("D", "H", "P", "E"):
                query_calls += len(ns)

    model, vectors = raw["model"], raw["vectors"]
    if not dense:
        require(model is None and vectors == {})
        return
    require(type(model) is dict and set(model) == {"version", "calls", "texts", "startup_ns", "probe_ns"})
    require(_positive(model["startup_ns"]) and _positive(model["probe_ns"])
            and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", model["version"]))
    documents = sum(len(f["gold"]) + len(f["excluded"]) for f in families)
    require(type(model["calls"]) is int and model["calls"] == 1 + len(families) + query_calls
            and type(model["texts"]) is int and model["texts"] == 2 + documents + query_calls)
    require(type(vectors) is dict)
    a, b = bge.recover(vectors, bge.PROBE)
    require(a != b)


def compare_families(rows, method):
    """Each family has exactly two phrasings. Compare sums to avoid extra rounding."""
    gains = defaultdict(float)
    for row in rows:
        if row["strategy"] == method:
            gains[row["family_id"]] += row["recall"]
        if row["strategy"] == "S":
            gains[row["family_id"]] -= row["recall"]
    return {"wins": sum(d > 0 for d in gains.values()), "ties": sum(d == 0 for d in gains.values()),
            "losses": sum(d < 0 for d in gains.values()),
            "regressions": [family for family, delta in gains.items() if delta < 0]}


def evaluate(raw, *, dense, scoring_ns=None, ablation=False):
    """Recreate every ranking from observed vectors and compare the isolated worker's hash."""
    families = development()
    strategies = "SLFDH" if dense else "SLF"
    ranker_class = Ranker
    if ablation:
        from scripts.ci.ablation_worker import ALL, AblationRanker
        require(dense)
        strategies, ranker_class = ALL, AblationRanker
    _check_trial(raw, families, dense, strategies)
    expected = set(map(bge.key, bge.PROBE)) if dense else set()

    def recover(texts):
        expected.update(map(bge.key, texts))
        return bge.recover(raw["vectors"], texts)

    rows, costs = [], []
    for index, family in enumerate(families):
        encoded = dense and "failure" not in raw["indices"][index]
        ranker = ranker_class(family["files"], family["target"], recover if encoded else None)
        for variant_index, kind in enumerate(VARIANTS):
            slots = raw["slots"][index * len(VARIANTS) + variant_index]
            query = family["queries"][kind]
            for method in strategies:
                slot = slots[method]
                candidates = []
                if slot["status"] == "ok":
                    candidates = ranker.search(query, method)
                    require(worker.digest(candidates) == slot["digest"])
                elif method in ("D", "H", "P", "E") and bge.key(query) in raw["vectors"]:
                    recover([query])
                start = perf_counter_ns()
                rows.append(score(family, kind, method, candidates, status=slot["status"]))
                costs.append(perf_counter_ns() - start)
    require(expected == raw["vectors"].keys())
    if scoring_ns is not None:
        require(type(scoring_ns) is list and len(scoring_ns) == len(rows))
        costs = scoring_ns

    summary, timing = {}, {}
    for method in strategies:
        subset = [row for row in rows if row["strategy"] == method]
        summary[method] = summarize(subset)
        summary[method]["vs_symbol"] = compare_families(rows, method)
        elapsed = [s[method]["ns"] for s in raw["slots"] if s[method]["status"] == "ok"]
        key = "dense" if method in ("D", "H", "P", "E") else "lexical"
        timing[method] = {
            "index_us": percentiles(row[key] for row in raw["indices"]
                                    if key == "lexical" or "failure" not in row),
            "first_us": percentiles(series[0] for series in elapsed),
            "warm_us": percentiles(t for series in elapsed for t in series[1:]),
            "score_us": percentiles(t for row, t in zip(rows, costs, strict=True)
                                    if row["strategy"] == method),
        }
    return {"rows": rows, "scoring_ns": costs, "summary": summary, "timing": timing,
            "status": "passed" if all(row["status"] == "ok" for row in rows) else "failed"}
