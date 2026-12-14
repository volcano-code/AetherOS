"""Host-only scoring of complete candidate pools, top-three ranks and budgeted prefixes."""

from statistics import fmean

from aetheros.retrieval import benchmark
from aetheros.retrieval.index import Index

from .corpus import VARIANTS


_LIMITS = {"S": 5, "L": 5, "D": 5, "F": 10, "H": 15, "P": 15, "E": 15}
_STATUSES = ("ok", "timeout", "error")


def _verified(files, target, index, candidates):
    # Reconstruct every full statement independently of the ranker's Index.read.
    # Removing each accepted span also rejects duplicates anywhere in a fused pool.
    allowed = benchmark._blocks(files, target, index)
    verified = {}
    for ref in candidates:
        span = benchmark._span(ref)
        expected = allowed.pop(span, None)
        if (ref != expected
                or any(type(ref[k]) is not str for k in ("text", "revision", "sha256"))):
            raise ValueError("duplicate or unverified citation")
        verified[span] = expected
    return verified


def score(family: dict, variant: str, strategy: str, candidates: list[dict], *,
          status: str = "ok") -> dict:
    """Score one slot of a decoded family, retaining ranks but no source or rationales."""
    if (type(strategy) is not str or strategy not in _LIMITS
            or type(variant) is not str or variant not in VARIANTS
            or type(status) is not str or status not in _STATUSES
            or type(candidates) is not list or len(candidates) > _LIMITS[strategy]
            or (status != "ok" and candidates)):
        raise ValueError("invalid retrieval slot")

    files, target = family["files"], family["target"]
    index = Index(files, target)
    verified = _verified(files, target, index, candidates)
    gold = {benchmark._span(r): {k: r[k] for k in ("path", "start", "end")} for r in family["gold"]}
    ranks = {span: n for n, span in enumerate(verified, 1)}
    top = dict(list(verified.items())[:benchmark.K])
    base = {"issue": family["queries"][variant], "target": target, "source": files[target]}
    result = benchmark._score(base, gold, top)

    missed = []
    for ref in result["missed"]:
        rank = ranks.get(benchmark._span(ref))
        reason = "candidate" if rank is None else "rank" if rank > benchmark.K else "budget"
        missed.append({**ref, "rank": rank, "reason": reason})

    row = {
        "family_id": family["id"], "category": family["category"], "revision": index.revision,
        "variant": variant, "strategy": strategy, "status": status,
        "candidates": [{k: v for k, v in ref.items() if k != "text"} for ref in verified.values()],
        "gold_count": len(gold), "kept": result["returned"], "truncated": result["truncated"],
        "context_bytes": result["context_bytes"], "missed": missed,
        "hits": result["hits"], "recall": result["recall_at_3"],
        "full_coverage": result["full_coverage"], "precision": result["precision"],
    }
    for prefix, pool in (("candidate_", verified), ("top3_", top)):
        hits = len(gold.keys() & pool.keys())
        row[prefix + "hits"] = hits
        row[prefix + "recall"] = hits / len(gold)
        row[prefix + "full_coverage"] = hits == len(gold)
        row[prefix + "precision"] = hits / len(pool) if pool else None
    return row


def summarize(rows: list[dict]) -> dict:
    """Aggregate one strategy's scored pairs. Empty counts exclude failed slots."""
    if type(rows) is not list or not rows:
        raise ValueError("empty retrieval report")
    strategy = rows[0]["strategy"]
    families = {}
    for row in rows:
        pair = families.setdefault(row["family_id"], {})
        variant = row["variant"]
        if (strategy not in _LIMITS or row["strategy"] != strategy or row["status"] not in _STATUSES
                or variant not in VARIANTS or variant in pair):
            raise ValueError("invalid or duplicate retrieval slot")
        pair[variant] = row
    for pair in families.values():
        snapshots = {(r["revision"], r["category"], r["gold_count"]) for r in pair.values()}
        if len(pair) != len(VARIANTS) or len(snapshots) != 1:
            raise ValueError("incomplete or mismatched retrieval pair")

    def total(key):
        return sum(row[key] for row in rows)

    ok = [r for r in rows if r["status"] == "ok"]
    summary = {
        "strategy": strategy, "families": len(families), "queries": len(rows),
        "gold_count": total("gold_count"),
        "candidate_count": sum(len(r["candidates"]) for r in rows),
        "top3_count": sum(min(benchmark.K, len(r["candidates"])) for r in rows),
        "kept": total("kept"), "truncated": total("truncated"),
        "context_bytes": total("context_bytes"), "mean_bytes": total("context_bytes") / len(rows),
        "empty_candidates": sum(not r["candidates"] for r in ok),
        "empty": sum(not r["kept"] for r in ok),
        "timeout": sum(r["status"] == "timeout" for r in rows),
        "error": sum(r["status"] == "error" for r in rows),
    }
    for prefix, count in (("candidate_", "candidate_count"), ("top3_", "top3_count"), ("", "kept")):
        hits = total(prefix + "hits")
        full = prefix + "full_coverage"
        summary[prefix + "hits"] = hits
        summary[prefix + "macro_recall"] = fmean(
            fmean(r[prefix + "recall"] for r in pair.values()) for pair in families.values()
        )
        summary[prefix + "full_queries"] = total(full)
        summary[prefix + "full_families"] = sum(
            all(r[full] for r in pair.values()) for pair in families.values()
        )
        summary[prefix + "precision"] = hits / summary[count] if summary[count] else None
    return summary
