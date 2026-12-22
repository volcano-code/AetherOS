"""Reconcile completed proposals and confirmed partial calls without estimating missing usage."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("paired_audit", ROOT / "replay.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)

STAGES = [("fixed", "fixed"), ("search", "autonomous/turn-1"),
          ("rank", "autonomous/turn-2"), ("decision", "autonomous/turn-3"), ("editor", "edit")]


def partial(root, row, supplement):
    """Verify the hash and matching launch marker of every completed call before interruption."""
    folder = root / "partial"
    if supplement:
        folder /= row["slot"]["id"]

    def read(name):
        path = folder / name
        data = path.read_bytes()
        audit.expect(not path.is_symlink() and sha256(data).hexdigest() == row["partial"][name],
                     "partial evidence drift")
        return data

    calls = []
    pending = []
    for label, name in STAGES:
        if name + ".started" not in row["partial"]:
            audit.expect(name + ".json" not in row["partial"], "orphan partial turn")
            continue
        goal = read(name + ".started").decode()
        audit.expect(audit.is_hash(goal), "invalid launch marker")
        if name + ".json" not in row["partial"]:
            pending.append(label)
            continue
        turn = audit.parse(read(name + ".json"))
        audit.expect(turn["prompt_sha256"] == goal and not pending, "unbound partial response")
        calls.append((label, turn))
    info = (audit.parse(read("failure.json")) if supplement else
            audit.parse((root / "interruption.json").read_bytes()))
    audit.expect(info["slot"] == row["slot"]["id"], "wrong failure")
    return calls, pending, info


def breakdown(root, row, supplement):
    if row.get("status") == "missing":
        return [], [], {}
    if row.get("status") == "unknown":
        return partial(root, row, supplement)
    trace = row["trace"]
    if row["slot"]["arm"] == "A":
        turns = [("fixed", trace["location"])] if trace["location"] else []
    else:
        items = (trace["turns"] if "turns" in trace else
                 [s["turn"] for s in trace["location"]["steps"]])
        turns = [(STAGES[i+1][0], t) for i, t in enumerate(items)]
    if trace.get("editor"):
        turns.append(("editor", trace["editor"]))
    return turns, [], {}


def add_usage(turns, sessions):
    per_turn = []
    for label, turn in turns:
        m, r = turn["metrics"], turn["runtime"]
        token = m["usage"]
        audit.expect(m["usage_source"] == "ollama" and m["live_attempts"] == 0
                     and r["requests"] == m["provider_attempts"] == 1
                     and r["cleanup_confirmed"] is r["termination_confirmed"] is True
                     and r["session_sha256"] not in sessions and audit.is_hash(r["session_sha256"])
                     and m["local_inference"]["response_sha256"] == audit.raw_hash(turn["response"].encode())
                     and all(audit.number(token[key], 1) for key in audit.USAGE)
                     and token["prompt_tokens"] + token["completion_tokens"] == token["total_tokens"]
                     and 0 < token["completion_tokens"] <= 192 and token["total_tokens"] <= 8192
                     and audit.number(m["provider_ms"]), "invalid partial usage")
        sessions.add(r["session_sha256"])
        per_turn.append(dict(stage=label, provider_ms=m["provider_ms"], **token))
    return per_turn


def distribution(values):
    known = [v for v in values if v is not None]
    return dict(n=len(known), total=sum(known) if len(values) == len(known) else None,
                observed=sum(known) if known else None, median=median(known) if known else None,
                maximum=max(known) if known else None)


def matched_costs(rows):
    """Descriptive comparison only. A complete pair of clocks need not be a graded pair."""
    fields = ("calls", "tokens", "elapsed_ms")
    pairs = {}
    for row in rows:
        if all(row[k] is not None for k in fields):
            pairs.setdefault(row["case"], {})[row["arm"]] = row
    common = [task for task, pair in pairs.items() if pair.keys() == {"A", "B"}]
    arms = {a: {k: sum(pairs[task][a][k] for task in common) if common else None
                for k in fields} for a in "AB"}
    return dict(cases=common, arms=arms)


def group(rows):
    turns = [step for row in rows for step in row["turns"]]
    return dict(positions=len(rows), reached=sum(r["status"] != "missing" for r in rows),
                confirmed_calls=len(turns),
                pending_markers=sum(len(r["pending"]) for r in rows),
                confirmed={k: sum(t[k] for t in turns) if turns else None
                           for k in (*audit.USAGE, "provider_ms")},
                confirmed_stages=dict(Counter(t["stage"] for t in turns)),
                proposal_tokens=distribution([r["tokens"] for r in rows]),
                proposal_ms=distribution([r["elapsed_ms"] for r in rows]),
                test_runs=sum(r["test_runs"] for r in rows),
                test_ms=sum(r["test_ms"] for r in rows if r["test_runs"])
                if any(r["test_runs"] for r in rows) else None)


def review(root, *, supplement=False, sessions=None):
    summary = audit.check(root, supplement=supplement)
    frozen = audit.parse((root / "frozen.json").read_bytes())
    report = audit.parse((root / "report.json").read_bytes())
    if sessions is None:
        sessions = set()
    rows = []
    for row, result, grade in zip(frozen["results"], report["rows"], report["grades"], strict=True):
        turns, pending, info = breakdown(root, row, supplement)
        usage = add_usage(turns, sessions)
        if result["calls"] is not None:
            audit.expect(len(usage) == result["calls"] and
                         sum(t["total_tokens"] for t in usage) == result["tokens"], "wrong total")
        receipt = (grade or {}).get("receipt") or {}
        tests = receipt.get("after", []) + receipt.get("clean", [])
        scores = {t["suite"]: [t["matched"], t["total"]] for t in receipt.get("after", [])}
        rows.append(dict(result, turns=usage, pending=pending, failure=info.get("category")
                         or (grade or {}).get("error"), failure_wall_ms=info.get("wall_ms"),
                         test_runs=len(tests), test_ms=sum(t["duration_ms"] for t in tests) if tests else None,
                         checks=scores, clean=bool(receipt.get("clean"))))
    return dict(kind="supplement" if supplement else "primary", summary=summary, rows=rows,
                matched_costs=matched_costs(rows),
                costs={a: group([r for r in rows if r["arm"] == a]) for a in "AB"}, overall=group(rows))


def export_csv(path, studies):
    with path.open("x", newline="", encoding="utf-8-sig") as output:
        writer = csv.writer(output)
        writer.writerow(["批次", "顺序", "位置", "取证策略", "状态", "已确认调用", "未结算标记",
                         "已知输入Token", "已知输出Token", "已知Token合计", "完整提案Token",
                         "模型调用已知耗时毫秒", "提案耗时毫秒", "中断前用时毫秒",
                         "上游通过", "上游总数", "独立通过", "独立总数", "有回执测试次数", "有回执测试耗时毫秒"])
        for item in studies:
            for i, r in enumerate(item["rows"], 1):
                known = group([r])
                m = known["confirmed"]
                writer.writerow(["主批次" if item["kind"] == "primary" else "补充实验", i, r["id"],
                                 "固定检索" if r["arm"] == "A" else "自主取证", r["status"],
                                 known["confirmed_calls"] if r["turns"] or r["calls"] == 0 else None,
                                 len(r["pending"]) if r["status"] != "missing" else None,
                                 m["prompt_tokens"], m["completion_tokens"], m["total_tokens"], r["tokens"],
                                 m["provider_ms"], r["elapsed_ms"], r["failure_wall_ms"],
                                 *r["checks"].get("native", [None, None]),
                                 *r["checks"].get("independent", [None, None]), r["test_runs"], r["test_ms"]])


def all_studies(root):
    sessions = set()
    return [review(root, sessions=sessions),
            review(root / "supplement", supplement=True, sessions=sessions)]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, help="New CSV file. Empty cells denote unavailable data.")
    args = parser.parse_args()
    studies = all_studies(ROOT)
    if args.csv:
        export_csv(args.csv, studies)
    print(json.dumps(studies, ensure_ascii=False, indent=2, allow_nan=False))
