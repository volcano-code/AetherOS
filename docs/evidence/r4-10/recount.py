"""Standard-library recount of R4-10. Never import or execute proposed code.

The index must come from a trusted checkout. To verify source-dependent ranks,
prompts, regenerated diffs and actual isolated tests use aetheros_ten_verify.py --repo PATH --execute.
"""
import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
from uuid import UUID

PLAN = "93c90b46e7d5ca5a4156e455728ac469068f14ff73280635735cf7099d751501"
PENDING_EDIT = "f8db1c2c2ce151d7062a0098a1390e090309b080f498f78fc3f39765c4e42575"
FILES = ("catalog.json", "retrieval.json", "plan.json", "frozen.json", "report.json", "development.json")
KEYS = [f"T{i:02}" for i in range(1, 11)]
SYMBOLS = {
    "T01": "to_hashable", "T02": "image_alpha_fix", "T03": "NodeOutput.from_dict",
    "T04": "ImageBatch.batch", "T05": "AppSettings.get_settings", "T06": "load_extra_path_config",
    "T07": "SplitSigmas.get_sigmas", "T08": "OpenCodeBridge._is_azure",
    "T09": "ChatSession.get_ai_response", "T10": "_parse_benchmark_agent_config",
}
SUMS = ("model_calls", "mcp_calls", "public_runs", "prompt_tokens", "completion_tokens",
        "total_tokens", "encoding_ms", "model_ms", "public_ms", "generation_ms", "grade_ms")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def parse(text):
    def unique(pairs):
        d = dict(pairs)
        require(len(pairs) == len(d), "duplicate keys")
        return d
    return json.loads(text, object_pairs_hook=unique,
                      parse_constant=lambda _: require(False, "unexpected numeric value"))


def sha(raw):
    return sha256(raw).hexdigest()


def fingerprint(value):
    return sha(json.dumps(value, ensure_ascii=False, separators=(",", ":"),
                          sort_keys=True, allow_nan=False).encode())


def grant(batch, slot, proposal):
    action = fingerprint(dict(batch=batch, slot=slot, proposal=proposal, scope="temporary_git_index_and_isolated_tests"))
    return dict(action_sha256=action, by="scripted-evaluation", status="approved")


def unique(ident, seen):
    require(UUID(ident).version == 4 and ident not in seen, "duplicate run")
    seen.add(ident)


def integer(value, low=0):
    return type(value) is int and low <= value < 2**53


def receipt(r, ref, backend, seen):
    unique(r["run_id"], seen)
    require(r["backend_digest"] == backend and all(r[k] == ref[k] for k in (
        "collection_sha256", "total", "suite"))
        and integer(r["duration_ms"]) and integer(r["matched"])
        and integer(r["total"], 1) and r["matched"] <= r["total"]
        and all(re.fullmatch("[0-9a-f]{64}", r[k]) for k in (
            "revision", "collection_sha256", "observed_sha256")), "bad receipt")
    if r["suite"] == "public":
        examples = r["examples"]
        require(len(examples) == r["total"] and len(ref["examples"]) == len(examples)
                and all(x["passed"] is (x["actual"] == x["expected"])
                        and (x["input"], x["expected"]) == (y["input"], y["expected"])
                        for x, y in zip(examples, ref["examples"], strict=True))
                and fingerprint([x["actual"] for x in examples]) == r["observed_sha256"]
                and sum(x["passed"] for x in examples) == r["matched"], "public outcome mismatch")
    return r["matched"] == r["total"]


def check_controls(record, backend, seen):
    refs = [record["public"]["fixed"], *record["fixed"]]
    require([r["suite"] for r in refs] == ["public", "regression", "independent"]
            and len({r["collection_sha256"] for r in refs}) == 3, "unexpected suites")
    for label in ("parent", "fixed"):
        for r, ref in zip([record["public"][label], *record[label]], refs, strict=True):
            require(receipt(r, ref, backend, seen) == (label == "fixed")
                    and r["matched"] > 0, "inconclusive admission")


def verdict(key, batch, grade, outcome, last, controls, backend, seen):
    if outcome["status"] != "proposed":
        require(grade is None and all(a["status"] != "proposed" for a in outcome["attempts"]),
                "unapproved grade")
        return outcome["status"]
    proposal = outcome["attempts"][-1]
    require(proposal["status"] == "proposed" and last["stage"] == "probe"
            and last["public"]["matched"] == last["public"]["total"]
            and grade and last["tree"] == grade["tree"] and
            grade["grant"] == grant(batch, dict(case=key, id=key+"-final"), proposal),
            "not the approved tree")
    for phase in ("after", "clean"):
        failing = [r["suite"] for r, ref in zip(grade[phase], controls["fixed"], strict=True)
                   if not receipt(r, ref, backend, seen)]
        if phase == "after" and failing:
            require(grade["clean"] == [], "repeat on private failure")
            return failing[0]+"_failed"

    def comparable(rows):
        return [{k: v for k, v in row.items() if k not in ("duration_ms", "run_id")} for row in rows]

    return "passed" if comparable(grade["after"]) == comparable(grade["clean"]) else "recheck_failed"


def public_reason(old, new):
    if new["matched"] == new["total"]:
        return "public_pass"
    if any(a["passed"] and not b["passed"] for a, b in zip(old["examples"], new["examples"], strict=True)):
        return "regression"
    if old["examples"] == new["examples"]:
        return "no_effect"
    return "partial" if new["matched"] > old["matched"] else "wrong_behavior"


def models(turns, plan, session):
    for t in turns:
        u = t["usage"]
        require(t["sha256"] == fingerprint({k: v for k, v in t.items() if k != "sha256"})
                and t["model"] == plan["model"]["base"]["manifest_sha256"] and t["version"] == session["version"]
                and integer(t["elapsed_ms"]) and integer(t["elapsed_ns"], 1)
                and t["elapsed_ns"] < (t["elapsed_ms"]+1)*1_000_000
                and t["finish"] in ("length", "stop") and type(t["response"]) is str
                and all(integer(u[k], 1) for k in ("prompt_tokens", "completion_tokens", "total_tokens"))
                and u["prompt_tokens"]+u["completion_tokens"] == u["total_tokens"] <= 8192
                and u["completion_tokens"] <= plan["limits"]["tokens_per_call"], "invalid model metrics")


def interruption(frozen):
    stop, last = frozen["termination"], frozen["continuation"]
    session = last["session"]
    require(set(frozen) == {"plan_sha256", "catalog_sha256", "termination", "continuation", "generation_ms",
                            "usage_is_lower_bound", "rows"}
            and frozen["usage_is_lower_bound"] is True and integer(frozen["generation_ms"])
            and set(stop) == {"case", "stage", "driver_exit", "session_sha256", "version",
                              "state_before_removal", "removed"}
            and stop["case"] == "T09" and stop["stage"] == "edit" and integer(stop["driver_exit"])
            and stop["driver_exit"] == 143 and stop["state_before_removal"] == "running"
            and stop["removed"] is True, "unexpected termination")
    require(set(last) == {"case", "generation_ms", "session"} and last["case"] == "T10"
            and integer(last["generation_ms"]) and last["generation_ms"] >= frozen["rows"][-1]["elapsed_ms"]
            and set(session) == {"session_sha256", "version", "exited", "removed"}
            and session["exited"] is session["removed"] is True
            and re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", stop["version"])
            and session["version"] == stop["version"] and session["session_sha256"] != stop["session_sha256"]
            and all(re.fullmatch("[0-9a-f]{64}", x["session_sha256"]) for x in (stop, session)),
            "unexpected continuation")


TRANSFER = "d9849bc40d646179197651797438822559c9fe92a451aba2362a5db28043c0e7"
TRANSFER_KEYS = [f"U{i:02}" for i in range(1, 11)]


def trace_check(row, task, parent, seen, backend):
    trace = row["trace"]
    unique(trace["run_id"], seen)
    samples = parent["examples"]
    require(trace["backend"] == backend and integer(trace["duration_ms"])
            and trace["public_sha256"] == parent["collection_sha256"]
            and len(trace["paths"]) == len(trace["outputs"]) == len(samples)
            and all(len(path) <= 60 for path in trace["paths"]), "invalid trace")
    d = row["decision"]
    cite = d["selected"]
    consistent = trace["outputs"] == [x["actual"] for x in samples]
    require(d["consistent"] is consistent and d["candidates"][0] == cite
            and cite["path"] in task["readable"] and cite["revision"] == task["parent"]["commit"],
            "wrong selection")
    executed = []
    for path in trace["paths"]:
        lines = []
        for file, name, first, n, event in path:
            require(file in task["readable"] and integer(first, 1) and integer(n, first)
                    and event in {"line", "exception"}, "trace scope")
            if (file == cite["path"] and name == cite["symbol"].split(".")[-1]
                    and first <= cite["function_start"] and cite["start"] <= n <= cite["end"]
                    and event == "line"):
                lines.append(n)
        executed.append(lines)
    used = consistent and any(p and not x["passed"] for p, x in zip(executed, samples, strict=True))
    require(d["used_trace"] is used and d["paths"] == (executed if consistent else []), "trace drift")


def recount(catalog, indices, plan, frozen, report, transfer=False):
    batch, backend = report["batch_sha256"], plan["backend"]
    keys, pin = (TRANSFER_KEYS, TRANSFER) if transfer else (KEYS, PLAN)
    require(frozen["plan_sha256"] == pin and plan["schedule"] == catalog["schedule"] == keys
            and set(catalog["controls"]) == set(keys), "wrong batch")
    if transfer:
        require(set(frozen["sessions"]) == set(keys) and frozen["generation_ms"] ==
                sum(s["elapsed_ms"] for s in frozen["sessions"].values()), "session mismatch")
    else:
        require(frozen["catalog_sha256"] == plan["catalog_sha256"] and set(indices) == set(keys), "catalog")
        interruption(frozen)
    seen, rows = set(), []
    for key, spec, row, grade in zip(keys, catalog["tasks"], frozen["rows"], report["grades"], strict=True):
        require(key == row["case"] == spec["key"] and (transfer or indices[key] == row["index"]), "wrong task")
        ctl = catalog["controls"][key]
        check_controls(ctl, backend, seen)
        d, events = row["decision"], row["events"]
        attempts = d["attempts"]
        turns = [e["turn"] for e in events if "turn" in e]
        reads = [e["proof"] for e in events if e["stage"] == "read"]
        probes = [e for e in events if e["stage"] == "probe"]
        tested = [a for a in attempts if a["probe"] is not None]
        stages = [e["stage"] for e in events]
        steps = [s for s in stages if s != "probe"]
        if transfer:
            trace_check(row, spec, ctl["public"]["parent"], seen, backend)
            session = frozen["sessions"][key]
            sid = session["session_sha256"]
            require(re.fullmatch("[0-9a-f]{64}", sid) and sid not in seen
                    and session["exited"] is session["removed"] is True
                    and session["elapsed_ms"] >= row["elapsed_ms"]
                    and steps in (["read"], ["read", "edit"], ["read", "edit", "correct"])
                    and len(reads) == 1 and bool(turns) == (d["status"] != "off_scope"), "invalid session")
            seen.add(sid)
        else:
            session = frozen["continuation"]["session"] if key == "T10" else frozen["termination"]
            require(steps in (["locate"], ["locate", "read"], ["locate", "read", "edit"],
                              ["locate", "read", "edit", "correct"]), "missing localization")
        require(len(turns) == len(steps)-len(reads) <= plan["limits"]["turns"]
                and len(reads) <= 1 and len(tested) == len(probes) <= plan["limits"]["public_probes"]
                and len({x["candidate_sha256"] for x in tested}) == len(tested)
                and sum(x["origin"] == "operator" for x in attempts) <= plan["limits"]["operator_probes"],
                "stage limits")
        models(turns, plan, session)
        interrupted = key == "T09"
        require(set(row) == {"case", "trace" if transfer else "index", "events", "decision",
                             "pending" if interrupted else "elapsed_ms"}
                and (d["status"] == "interrupted") == interrupted, "unexpected interruption")
        if interrupted:
            require(stages == ["locate", "read"] and d["selected"] and not attempts
                    and d["reason"] == "driver_exit_143"
                    and set(events[0]) == {"stage", "input_sha256", "turn"}
                    and set(events[1]) == {"stage", "input_sha256", "proof"}
                    and row["pending"] == dict(stage="edit", input_sha256=PENDING_EDIT),
                    "wrong interrupt boundary")
        for proof in reads:
            require([x["tool"] for x in proof] in (["search", "read"], ["search", "read", "read"]),
                    "unexpected MCP calls")
            for step in proof:
                unique(step["receipt"]["effect_id"], seen)
        cite = d["selected"] or {}
        if cite and not transfer:
            rank = parse(turns[0]["response"])["rank"]
            require(rank in {str(i+1) for i in range(len(d["matches"]))}
                    and d["matches"][int(rank)-1] == cite and cite["path"] in spec["readable"]
                    and cite["revision"] == spec["parent"]["commit"], "invalid selection")
        public = ctl["public"]["parent"]
        for n, (a, e) in enumerate(zip(tested, probes, strict=True), 1):
            slot = dict(id=key+"-public-"+str(n), case=key, attempt=n)
            proposed = dict(scope="public_only", patch_sha256=a["patch_sha256"],
                            candidate_sha256=a["candidate_sha256"], public_sha256=public["collection_sha256"])
            passed = receipt(e["public"], public, backend, seen)
            require(a["probe"] == n and e["grant"] == grant(pin, slot, proposed)
                    and re.fullmatch("[0-9a-f]{40}", e["tree"])
                    and a["reason"] == public_reason(public, e["public"])
                    and a["status"] == ("proposed" if passed else "public_failed")
                    and (not passed or (a is attempts[-1] and e is events[-1])), "invalid probe")
        status = verdict(key, batch, grade, d, events[-1], ctl, backend, seen)
        test_ms = sum(e["public"]["duration_ms"] for e in probes)
        model_ms = sum(t["elapsed_ms"] for t in turns)
        # No clock reading exists for the interrupted position. Count only its locate receipt.
        observed = model_ms if interrupted else row["elapsed_ms"]
        require(integer(observed) and observed >= test_ms + model_ms, "latency")
        # A target function list is published separately and never accompanies a model request.
        found = cite.get("path") == spec["writable"] and cite.get("symbol") == (spec["symbol"] if transfer else SYMBOLS[key])
        rows.append(dict(case=key, repository=spec["repository"], located=found,
                         selected=cite.get("symbol"), status=status, reason=d["reason"],
                         source=attempts[-1]["origin"] if grade else None,
                         executed_feedback=bool(attempts and attempts[0]["status"] == "public_failed"
                                                and "correct" in stages),
                         first=attempts[0]["reason"] if attempts else d["reason"],
                         coordinated=any(len(a["operation"]) > 1 for a in tested if a["origin"] != "operator"),
                         model_calls=len(turns), mcp_calls=sum(map(len, reads)), public_runs=len(probes),
                         encoding_ms=0 if transfer else row["index"]["elapsed_ms"],
                         public_ms=test_ms, model_ms=model_ms,
                         generation_ms=observed,
                         grade_ms=sum(t["duration_ms"] for k in ("after", "clean") for t in (grade or {}).get(k, [])),
                         **{k: sum(t["usage"][k] for t in turns) for k in (
                             "prompt_tokens", "completion_tokens", "total_tokens")}))
        if transfer:
            rows[-1].update(used_trace=d["used_trace"], tracing_ms=row["trace"]["duration_ms"])
    success = [x for x in rows if x["status"] == "passed"]
    summary = dict(tasks=len(rows), passed=len(success), target_met=len(success) >= 4, paid_calls=0,
                   by_source=dict(Counter(x["source"] for x in success)),
                   statuses=dict(Counter(x["status"] for x in rows)),
                   located=sum(x["located"] for x in rows), executed=sum(x["public_runs"] > 0 for x in rows),
                   executed_feedback=sum(x["executed_feedback"] for x in rows),
                   recovered_after_execution=sum(x["executed_feedback"] for x in success),
                   model_only=sum(x["source"] in ("edit", "correct") for x in success),
                   graded=sum(bool(g) for g in report["grades"]),
                   **{k: sum(x[k] for x in rows) for k in SUMS})
    if transfer:
        summary.update(traced=sum(r["used_trace"] for r in rows), tracing_ms=sum(r["tracing_ms"] for r in rows))
    else:
        summary.update(usage_is_lower_bound=True, pending_requests=1)
    require(fingerprint(rows) == fingerprint(report["rows"])
            and fingerprint(summary) == fingerprint(report["summary"])
            and (transfer or frozen["generation_ms"] == summary["generation_ms"]), "recount failed")
    return summary


def checked(root, transfer=False):
    files = ("plan.json", "frozen.json", "report.json") if transfer else FILES

    def read(name):
        path = root / name
        require(path.is_file() and not path.is_symlink()
                and path.stat().st_size < 4*1024*1024, "bad evidence path")
        return path.read_bytes()

    contents = {}
    sums = {}
    lines = read("SHA256SUMS").decode("ascii").splitlines()
    for filename, line in zip(files, lines, strict=True):
        raw = read(filename)
        sums[filename] = sha(raw)
        require(line == sums[filename]+"  "+filename, "changed "+filename)
        contents[filename] = parse(raw)
    if transfer:
        plan, frozen, report = contents.values()
        require(sums["plan.json"] == TRANSFER and sums["frozen.json"] == report["batch_sha256"], "transfer pins")
        recount(plan, None, plan, frozen, report, True)
        return plan, plan, frozen, report
    catalog, indices, plan, frozen, report, dev = contents.values()
    require(sums["plan.json"] == PLAN and sums["catalog.json"] == plan["catalog_sha256"]
            and sums["retrieval.json"] == plan["retrieval_sha256"]
            and sums["frozen.json"] == report["batch_sha256"]
            and dev["development_only"] is True, "unbound documents")
    recount(catalog, indices, plan, frozen, report)
    return catalog, plan, frozen, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, help="new CSV with one row per task")
    parser.add_argument("--transfer", action="store_true", help="recount only the separate transfer cohort")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    _, _, _, report = checked(root/"transfer" if args.transfer else root, args.transfer)
    if args.csv:
        with args.csv.open("x", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(report["rows"][0]))
            writer.writeheader()
            writer.writerows(report["rows"])
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
