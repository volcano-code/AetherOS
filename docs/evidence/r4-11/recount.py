"""Recount paired R4-11 evidence with the standard library. Never execute a proposed edit.

Use a trusted checkout of both evidence directories. This verifies recorded
initial prompt hashes and outcomes. Recreating the actual source, prompt text,
patches and isolated test results also requires the upstream Git objects.
"""
import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy

PLAN = "2a9a22f41f21e7a2b60c5dee49a18ea20ab524a67425a0c00224f9ec163334ef"
FILES = ("plan.json", "traces.json", "frozen.json", "report.json")
KEYS = [f"V{i:02}" for i in range(1, 11)]
ARMS = ["q8", "r32"]
ROOT = Path(__file__).resolve().parent
COMMON = ROOT.parent / "r4-10/recount.py"
if sha256(COMMON.read_bytes()).hexdigest() != "af459f57eb43069b8717776ec02783320ff4cebab1dc9b0fc9614e35ae6d6899":
    raise ValueError("unexpected shared receipt checker")
base = runpy.run_path(str(COMMON))
require, integer, fingerprint = base["require"], base["integer"], base["fingerprint"]
TOKENS = ("prompt_tokens", "completion_tokens", "total_tokens")
HINTS = {
    "no_effect": "Outputs unchanged. Reconsider which value or branch is used.",
    "partial": "Some examples still fail. Explain the remaining counterexample.",
    "regression": "A formerly correct result changed. Preserve that branch.",
    "wrong_behavior": "Execution still differs from expected. Rethink the transformation.",
    "compile_error": "Repair Python syntax. Try replacing a single complete statement.",
    "unknown_name": "Use only names bound by the original function.",
    "unknown_attribute": "Reuse existing attributes.",
    "new_call": "Use existing operations only.",
    "line_range": "Use labels from the function body.",
    "unbound_local": "Assign before reading on each branch.",
    "protected_effect": "Keep original effects unchanged.",
    "unchanged": "Change a computation, condition or returned value.",
    "output_truncated": "Return a much shorter edit.",
    "invalid_reply": "Return exactly the four required JSON strings. Escape newlines inside code.",
    "invalid_code": "Supply 1-40 Python lines, max 4096 bytes. Use spaces. Omit number labels.",
}


def digest(value):
    return type(value) is str and re.fullmatch("[0-9a-f]{64}", value)


def scoped(pin, arm):
    return fingerprint(dict(pin=pin, arm=arm))


def sessions(frozen):
    rows, slots, ids = frozen["rows"], {}, set()
    pairs = [(a, k) for a in ARMS for k in KEYS]
    require([(r["arm"], r["case"]) for r in rows] == pairs
            and all(integer(r["elapsed_ms"]) for r in rows)
            and integer(frozen["generation_ms"])
            and sum(r["elapsed_ms"] for r in rows) == frozen["generation_ms"], "invalid batch time or order")
    times = {pair: r["elapsed_ms"] for pair, r in zip(pairs, rows, strict=True)}
    for s in frozen["sessions"]:
        sid = s["session_sha256"]
        require(digest(sid) and sid not in ids and s["exited"] is s["removed"] is True and s["keys"]
                and re.fullmatch(r"\d+\.\d+\.\d+", s["version"]), "invalid model session")
        ids.add(sid)
        elapsed = 0
        for key in s["keys"]:
            pair = s["arm"], key
            require(pair in times and pair not in slots, "unbound or duplicate position")
            slots[pair] = s
            elapsed += times[pair]
        require(integer(s["elapsed_ms"]) and s["elapsed_ms"] >= elapsed, "invalid session time")
    require(set(slots) == set(pairs), "incomplete sessions")
    return slots


def answer(turn, failures, limit):
    """Mirror the frozen response schema, including truthful rejection of invalid answers."""
    if turn["finish"] == "length":
        return None, "output_truncated"
    try:
        reply = base["parse"](turn["response"])
        require(type(reply) is dict and set(reply) == ({"edits", "bad_row"} if failures else {"edits"})
                and (not failures or reply["bad_row"] in failures), "wrong reply")
        edits = reply["edits"]
        require(type(edits) is list and len(edits) <= limit and all(
            type(item) is dict and set(item) == {"at", "new"} and all(
                type(t) is str and t.strip() and len(t.encode()) <= 4096 for t in item.values())
            for item in edits), "invalid edits")
        return edits, None
    except (ValueError, RecursionError, OverflowError):
        return None, "invalid_reply"


def feedback(reason, edits, parent, observed):
    prior = None if edits is None else json.dumps(
        edits, sort_keys=True, ensure_ascii=False, separators=(",", ":"))[:384]
    result = dict(reason=reason, previous=prior, executed=observed is not None,
                  hint=HINTS.get(reason, "Edit a smaller range within this function or stop."))
    if observed:
        rows = observed["examples"]
        bad = [i for i, r in enumerate(rows) if not r["passed"]]
        require(bad, "feedback after success")
        result.update(failures=[str(i+1) for i in bad],
                      regressed=[str(i+1) for i in bad if parent["examples"][i]["passed"]],
                      actual=["OK" if r["passed"] else r["actual"][:128] for r in rows])
    return result


def read_proof(event, seen):
    proof = event["proof"]
    require(set(event) == {"stage", "input_sha256", "proof"} and
            [p["tool"] for p in proof] in (["search", "read"], ["search", "read", "read"]), "invalid read")
    for entry in proof:
        r = entry["receipt"]
        base["unique"](r["effect_id"], seen)
        require(digest(entry["args_sha256"]) and digest(entry["result_sha256"])
                and re.fullmatch("sha256:[0-9a-f]{64}", r["action_sha256"])
                and integer(r["elapsed_ns"]), "bad MCP receipt")


def validate_turn(event, session, plan):
    t = event["turn"]
    manifest = plan["model"]["arms"][session["arm"]][1]
    require(set(event) == {"stage", "input_sha256", "turn"}
            and set(t) == {"request_sha256", "elapsed_ms", "elapsed_ns", "version", "model",
                           "finish", "response", "usage", "sha256"}
            and digest(t["request_sha256"]) and set(t["usage"]) == set(TOKENS)
            and t["usage"]["total_tokens"] <= plan["model"]["options"]["num_ctx"]
            and len(t["response"].encode()) <= 32768, "model limits")
    profile = dict(model=dict(base=dict(manifest_sha256=manifest)), limits=plan["limits"])
    base["models"]([t], profile, session)


def validate_edits(edits, changes, cite):
    require(edits and len(changes) == len(edits), "wrong edit count")
    used = set()
    for edit, change in zip(edits, changes, strict=True):
        require(re.fullmatch(r"[1-9]\d{0,4}(-[1-9]\d{0,4})?", edit["at"]), "bad edit labels")
        labels = [int(x)+cite["start"]-1 for x in edit["at"].split("-")]
        a, b = labels[0], labels[-1]
        require(cite["start"] < a <= b <= cite["end"] and used.isdisjoint(range(a, b+1))
                and change["at"] == str(a) and change["end"] == str(b)
                and [s.strip() for s in change["new"].splitlines() if s.strip()] ==
                    [s.strip() for s in edit["new"].splitlines() if s.strip()], "unbound edit")
        used.update(range(a, b+1))


def probe(plan, row, attempt, event, number, seen):
    key = row["case"]
    parent = plan["controls"][key]["public"]["parent"]
    slot = dict(id=key+"-public-"+str(number), case=key, attempt=number)
    proposal = dict(scope="public_only", patch_sha256=attempt["patch_sha256"],
                    candidate_sha256=attempt["candidate_sha256"], public_sha256=parent["collection_sha256"])
    grant = base["grant"](scoped(PLAN, row["arm"]), slot, proposal)
    passed = base["receipt"](event["public"], parent, plan["backend"], seen)
    require(set(event) == {"stage", "input_sha256", "grant", "tree", "public"}
            and digest(proposal["patch_sha256"]) and digest(proposal["candidate_sha256"])
            and integer(attempt["probe"], 1) and number == attempt["probe"]
            and event["grant"] == grant and re.fullmatch("[a-f0-9]{40}", event["tree"])
            and event["input_sha256"] == fingerprint(dict(stage="probe", slot=slot, proposal=proposal, grant=grant))
            and attempt["reason"] == base["public_reason"](parent, event["public"])
            and attempt["status"] == ("proposed" if passed else "public_failed")
            and (not passed or (attempt is row["decision"]["attempts"][-1] and event is row["events"][-1])),
            "unbound public probe")


def trajectory(plan, spec, row, session, seen):
    decision, events = row["decision"], row["events"]
    limits, attempts = plan["limits"], decision["attempts"]
    cite = decision["selected"]
    stages = ["read"]
    origins = [a["origin"] for a in attempts]
    tested = [a for a in attempts if a["probe"] is not None]
    if cite["path"] != spec["writable"]:
        require(not attempts and decision["status"] == decision["reason"] == "off_scope", "wrong abstention")
    else:
        require((origins == ["edit"] and decision["status"] == "proposed")
                or (origins[:2] == ["edit", "correct"] and all(x == "operator" for x in origins[2:])),
                "wrong edit order")
        require(all(decision[k] == attempts[-1][k] for k in ("status", "reason")), "wrong decision")
    require(("feedback" in decision) == (len(attempts) >= 2)
            and origins.count("operator") <= limits["operator_probes"]
            and len({a["candidate_sha256"] for a in tested}) == len(tested) <= limits["public_probes"],
            "feedback or trial budget")
    for a in attempts:
        if a["origin"] != "operator":
            stages.append(a["origin"])
        if a["probe"] is not None:
            stages.append("probe")
    require([e["stage"] for e in events] == stages and all(digest(e["input_sha256"]) for e in events),
            "wrong event sequence")
    read_proof(events[0], seen)
    stream = iter(events[1:])
    public = plan["controls"][row["case"]]["public"]["parent"]
    number, failures = 0, []
    for n, a in enumerate(attempts):
        observed = edits = None
        if a["origin"] == "operator":
            op = a["operation"]
            require(a["probe"] is not None and type(op) is dict and op["rule"]
                    and (op.get("changes") or (integer(op.get("line"), 1) and "value" in op)),
                    "invalid operator")
        else:
            event = next(stream)
            validate_turn(event, session, plan)
            edits, error = answer(event["turn"], failures, limits["ranges"])
            if a["probe"] is None:
                require(a["status"] == "invalid" and a["operation"] is a["candidate_sha256"] is a["patch_sha256"] is None
                        and (a["reason"] == error if error else a["reason"] not in {"invalid_reply", "output_truncated"}),
                        "incorrect rejection")
            else:
                validate_edits(edits, a["operation"], cite)
        if a["probe"] is not None:
            number += 1
            event = next(stream)
            probe(plan, row, a, event, number, seen)
            observed = event["public"]
        if n == 0 and len(attempts) >= 2:
            detail = feedback(a["reason"], edits, public, observed)
            require(fingerprint(detail) == fingerprint(decision["feedback"]), "feedback drift")
            failures = detail.get("failures", [])


def result(plan, spec, row, batch, grade, seen):
    d, events, key = row["decision"], row["events"], row["case"]
    attempts, cite = d["attempts"], d["selected"]
    status = base["verdict"](key, scoped(batch, row["arm"]), grade, d, events[-1],
                             plan["controls"][key], plan["backend"], seen)
    turns = [e["turn"] for e in events if "turn" in e]
    probes = [e["public"] for e in events if "public" in e]
    public_ms = sum(p["duration_ms"] for p in probes)
    model_ms = sum(t["elapsed_ms"] for t in turns)
    require(row["elapsed_ms"] >= public_ms+model_ms, "impossible duration")
    return dict(arm=row["arm"], case=key, repository=spec["repository"],
                located=cite["path"] == spec["writable"] and cite["symbol"] == spec["symbol"],
                selected=cite["symbol"], status=status, reason=d["reason"],
                source=attempts[-1]["origin"] if grade else None, used_trace=d["used_trace"],
                executed_feedback=bool(attempts and attempts[0]["status"] == "public_failed" and len(turns) == 2),
                first=attempts[0]["reason"] if attempts else d["reason"],
                coordinated=any(len(a["operation"]) > 1 for a in attempts if a["probe"] and a["origin"] != "operator"),
                model_calls=len(turns), mcp_calls=len(events[0]["proof"]), public_runs=len(probes),
                encoding_ms=0, tracing_ms=row["trace"]["duration_ms"], public_ms=public_ms, model_ms=model_ms,
                generation_ms=row["elapsed_ms"],
                grade_ms=sum(x["duration_ms"] for phase in ("after", "clean") for x in (grade or {}).get(phase, [])),
                **{k: sum(t["usage"][k] for t in turns) for k in TOKENS})


def summarize(rows):
    passed = [r for r in rows if r["status"] == "passed"]
    return dict(tasks=len(rows), paid_calls=0, passed=len(passed), target_met=len(passed) >= 4,
                by_source=dict(Counter(r["source"] for r in passed)),
                statuses=dict(Counter(r["status"] for r in rows)), traced=sum(r["used_trace"] for r in rows),
                located=sum(r["located"] for r in rows), executed=sum(bool(r["public_runs"]) for r in rows),
                executed_feedback=sum(r["executed_feedback"] for r in rows),
                recovered_after_execution=sum(r["executed_feedback"] for r in passed),
                model_only=sum(r["source"] in ("edit", "correct") for r in passed),
                graded=sum(r["source"] is not None for r in rows),
                **{k: sum(r[k] for r in rows) for k in (*base["SUMS"], "tracing_ms")})


def calculate(plan, traces, frozen, batch, grades):
    require(plan["schedule"] == list(traces["records"]) == [t["key"] for t in plan["tasks"]] == KEYS
            and set(plan["controls"]) == set(KEYS) and plan["arms"] == ARMS
            and traces["plan_sha256"] == frozen["plan_sha256"] == PLAN, "wrong schedule")
    index, seen, rows = sessions(frozen), set(), []
    for key in KEYS:
        base["check_controls"](plan["controls"][key], plan["backend"], seen)
    for i, (row, grade) in enumerate(zip(frozen["rows"], grades, strict=True)):
        key, arm = row["case"], row["arm"]
        spec, decision = plan["tasks"][i % len(KEYS)], row["decision"]
        require(fingerprint(row["trace"]) == fingerprint(traces["records"][key]), "trace mismatch")
        if arm == ARMS[0]:
            trace = row["trace"]
            require(digest(trace["revision"]) and digest(trace["files_sha256"]), "invalid trace digests")
            base["trace_check"](row, spec, plan["controls"][key]["public"]["parent"], seen, plan["backend"])
        else:
            other = frozen["rows"][i-len(KEYS)]
            require(all(fingerprint(other["decision"][k]) == fingerprint(decision[k]) for k in (
                    "selected", "paths", "used_trace", "consistent", "candidates", "static_rank"))
                    and [e["input_sha256"] for e in row["events"] if e["stage"] in ("read", "edit")] ==
                        [e["input_sha256"] for e in other["events"] if e["stage"] in ("read", "edit")],
                    "different initial conditions")
        trajectory(plan, spec, row, index[arm, key], seen)
        rows.append(result(plan, spec, row, batch, grade, seen))
    groups = {arm: [x for x in rows if x["arm"] == arm] for arm in ARMS}
    summary = {arm: summarize(group) for arm, group in groups.items()}
    paired = dict(both=0, q8_only=0, r32_only=0, neither=0)
    for a, b in zip(groups["q8"], groups["r32"], strict=True):
        first, second = a["status"] == "passed", b["status"] == "passed"
        paired["both" if first and second else "q8_only" if first else "r32_only" if second else "neither"] += 1
    summary["paired"] = paired
    return dict(batch_sha256=batch, grades=grades, rows=rows, summary=summary)


def recount(plan, traces, frozen, report):
    rebuilt = calculate(plan, traces, frozen, report["batch_sha256"], report["grades"])
    require(fingerprint(rebuilt) == fingerprint(report), "recount failed")
    return rebuilt["summary"]


def checked(root):
    def read(name):
        path = Path(root) / name
        require(path.is_file() and not path.is_symlink() and path.stat().st_size < 8*1024*1024, "bad evidence path")
        return path.read_bytes()

    sums, docs = {}, []
    lines = read("SHA256SUMS").decode("ascii").splitlines()
    for name, line in zip(FILES, lines, strict=True):
        raw = read(name)
        sums[name] = sha256(raw).hexdigest()
        require(line == sums[name]+"  "+name, "changed "+name)
        docs.append(base["parse"](raw))
    plan, traces, frozen, report = docs
    require(sums["plan.json"] == PLAN and sums["traces.json"] == frozen["trace_sha256"]
            and sums["frozen.json"] == report["batch_sha256"], "unbound evidence")
    recount(plan, traces, frozen, report)
    return plan, frozen, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, help="write twenty paired observations to a new file")
    args = parser.parse_args()
    _, _, report = checked(ROOT)
    if args.csv:
        with args.csv.open("x", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(report["rows"][0]))
            writer.writeheader()
            writer.writerows(report["rows"])
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
