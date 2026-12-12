#!/usr/bin/env python3
"""Compare retained symbol prefixes with the unbudgeted three-strategy candidate union."""

import argparse
import json
from pathlib import Path
from statistics import fmean
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.retrieval.benchmark import STRATEGIES, load_cases  # noqa: E402
from aetheros.retrieval.index import Index  # noqa: E402
from scripts.verify_retrieval_evidence import EVIDENCE, load_verified  # noqa: E402

UNION = "union_of_three_top3"


def _span(ref):
    return ref["path"], ref["start"], ref["end"]


def _summarize(gold, selected):
    # Each snapshot keeps its own set: identical line numbers may hold different values.
    hits = {key: len(refs & selected[key]) for key, refs in gold.items()}
    missed = [key for key, refs in gold.items() if hits[key] < len(refs)]
    return {
        "hits": sum(hits.values()), "gold": sum(map(len, gold.values())),
        "selected": sum(map(len, selected.values())),
        "complete": len(gold) - len(missed), "missing": missed,
        "macro_recall": fmean(hits[key] / len(refs) for key, refs in gold.items()),
    }


def diagnose(record: dict, cases: list[dict]) -> dict:
    """Analyze a verified record and its matching, pinned public cases without reranking."""
    gold = {c["id"]: {_span(ref) for ref in c["gold"]} for c in cases}
    if not gold or len(gold) != len(cases) or not all(gold.values()):
        raise ValueError("empty or duplicate case, or missing evidence")
    rows = record["metrics"]["rows"]
    lookup = {(r["case_id"], r["strategy"]): r for r in rows}
    if len(lookup) != len(rows) or set(lookup) != {(k, s) for k in gold for s in STRATEGIES}:
        raise ValueError("incomplete or duplicate rankings")

    symbols, pool = {}, {}
    for case in cases:
        key = case["id"]
        revision = Index(case["files"], case["target"]).revision
        pool[key] = set()
        for strategy in STRATEGIES:
            row = lookup[key, strategy]
            ranked, kept = row["ranked_citations"], row["citations"]
            if (row["revision"] != revision or kept != ranked[:len(kept)]
                    or any(ref["revision"] != revision for ref in ranked)):
                raise ValueError("inconsistent ranking or snapshot")
            if strategy == "symbol":
                symbols[key] = [_span(ref) for ref in kept]
            if strategy in ("path", "symbol", "lexical"):
                pool[key].update(_span(ref) for ref in ranked[:3])

    results = {}
    for k in (1, 2, 3):
        stats = _summarize(gold, {key: set(refs[:k]) for key, refs in symbols.items()})
        stats["precision"] = stats["hits"] / stats["selected"] if stats["selected"] else None
        results[f"symbol@{k}"] = stats
    # This pool is a coverage diagnostic only. No context budget or precision claim.
    results[UNION] = _summarize(gold, pool)
    return {"version": 1, "status": "passed", "source": record["commit"],
            "cases": len(cases), "union_budget_applied": False, "results": results}


def main(argv=None):
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    try:
        result = diagnose(load_verified(EVIDENCE), load_cases())
    except (Exception, SystemExit):
        print(json.dumps({"status": "failed"}))
        return 1
    print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
