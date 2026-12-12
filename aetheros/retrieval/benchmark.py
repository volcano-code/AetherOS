"""Measure revision-bound retrieval over the frozen public cross-file issues.

Recall and coverage use the citations that fit the context. Precision is the
fraction of those citations that match a complete annotated range. Invalid
sources fail the run even if the context would have truncated them.
"""

import ast
from hashlib import sha256
import json
from pathlib import Path
from statistics import fmean

from .index import Index


CORPUS = Path(__file__).resolve().parents[2] / "evals" / "retrieval" / "v1.json"
CORPUS_SHA256 = "0829a5ded917ba0abcfd85a6a674b38dfe39c833c2ab0bdc3b1bdad653a5e6ed"
STRATEGIES = ("fixed", "path", "symbol", "lexical")
K = 3
MAX_CONTEXT_BYTES = 1200


def load_cases() -> list[dict]:
    """Pin both inputs and independently authored relevance annotations."""
    data = CORPUS.read_bytes()
    if sha256(data).hexdigest() != CORPUS_SHA256:
        raise ValueError("retrieval corpus drift")
    return json.loads(data)["cases"]


def _blocks(files, target, index):
    # Re-read the source directly: a bug in Index.read could affect both
    # search paths in exactly the same way.
    allowed = {}
    for path, source in files.items():
        if path == target:
            continue
        lines = source.splitlines()
        for stmt in ast.parse(source).body:
            decorators = getattr(stmt, "decorator_list", ())
            start = decorators[0].lineno if decorators else stmt.lineno
            end = stmt.end_lineno
            text = "\n".join(lines[start - 1:end])
            allowed[path, start, end] = {
                "path": path, "start": start, "end": end, "revision": index.revision,
                "sha256": sha256(text.encode()).hexdigest(), "text": text,
            }
    return allowed


def _span(ref):
    if (type(ref) is not dict or type(ref.get("path")) is not str
            or type(ref.get("start")) is not int or type(ref.get("end")) is not int):
        raise ValueError("invalid citation range")
    return ref["path"], ref["start"], ref["end"]


def _validated(ranking, allowed):
    if type(ranking) is not list or len(ranking) > K:
        raise ValueError("invalid ranked results")
    verified = {}
    for ref in ranking:
        span = _span(ref)
        if (span in verified or span not in allowed or ref != allowed[span]
                or any(type(ref[key]) is not str for key in ("text", "revision", "sha256"))):
            raise ValueError("duplicate or unverified citation")
        verified[span] = allowed[span]
    return verified


def _bytes(base, citations):
    payload = {**base, "citations": citations}
    return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _score(base, gold, verified):
    """Keep the longest ranked prefix. Never skip an expensive hit to fit a later one."""
    kept = []
    size = _bytes(base, [])
    if size > MAX_CONTEXT_BYTES:
        raise ValueError("fixed context exceeds budget")
    for citation in verified.values():
        proposed = _bytes(base, kept + [citation])
        if proposed > MAX_CONTEXT_BYTES:
            break
        kept.append(citation)
        size = proposed

    metadata = [{k: v for k, v in c.items() if k != "text"} for c in verified.values()]
    spans = list(verified)[:len(kept)]
    missed = [ref for span, ref in gold.items() if span not in spans]
    hits = len(gold) - len(missed)
    return {
        "ranked": len(verified), "ranked_citations": metadata,
        "returned": len(kept), "citations": metadata[:len(kept)],
        "truncated": len(verified) - len(kept), "context_bytes": size,
        "hits": hits, "gold_count": len(gold), "missed": missed, "full_coverage": not missed,
        "recall_at_1": int(bool(spans) and spans[0] in gold) / len(gold),
        "recall_at_3": hits / len(gold),
        "precision": hits / len(kept) if kept else None,
        "source_validity": 1.0 if kept else None,  # All ranked sources passed _validated.
    }


def _summary(rows):
    def total(key):
        return sum(row[key] for row in rows)

    returned = total("returned")
    return {
        "cases": len(rows), "ranked": total("ranked"), "returned": returned,
        "truncated": total("truncated"), "context_bytes": total("context_bytes"),
        "mean_bytes": total("context_bytes") / len(rows),
        "hits": total("hits"), "gold_count": total("gold_count"),
        "recall_at_1": fmean(r["recall_at_1"] for r in rows),
        "recall_at_3": fmean(r["recall_at_3"] for r in rows),
        "full_coverage": total("full_coverage"),
        "coverage_rate": total("full_coverage") / len(rows),
        "precision": total("hits") / returned if returned else None,
        "source_validity": 1.0 if returned else None,
    }


def evaluate(cases, search) -> dict:
    """Call search(case_id, strategy, issue, k) with no gold or grading feedback."""
    if not cases or len({c["id"] for c in cases}) != len(cases):
        raise ValueError("empty or duplicate cases")
    rows = []
    for case in cases:
        files, target = case["files"], case["target"]
        base = {"issue": case["issue"], "target": target, "source": files[target]}
        index = Index(files, target)
        allowed = _blocks(files, target, index)
        gold = {_span(ref): dict(ref) for ref in case["gold"]}
        if (not gold or len(gold) != len(case["gold"]) or not gold.keys() <= allowed.keys()
                or any(set(ref) != {"path", "start", "end"} for ref in gold.values())):
            raise ValueError("invalid evidence annotations")
        for strategy in STRATEGIES:
            ranking = [] if strategy == "fixed" else search(case["id"], strategy, base["issue"], K)
            verified = _validated(ranking, allowed)
            rows.append({"case_id": case["id"], "strategy": strategy, "revision": index.revision,
                         **_score(base, gold, verified)})

    summary = {s: _summary([r for r in rows if r["strategy"] == s]) for s in STRATEGIES}
    return {"budget": {"bytes": MAX_CONTEXT_BYTES, "k": K}, "rows": rows, "summary": summary}
