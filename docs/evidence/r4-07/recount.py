"""Independent R4-07 receipt recount using only Python's standard library.

This verifies the registry, recorded decisions, usage and test outcomes. Rebuilding
exact prompts, MCP projections and patch contents requires the source-aware replay.
No model output is executed. Supply the trusted SHA256SUMS digest out of band.
"""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
from uuid import UUID

PLAN = "5a4be36a3932ab57711ee9d1d0c66a27313185b51f4fe068542e936a85eede31"
FILES = ("plan.json", "frozen.json", "report.json")
SLOTS = [dict(id=case + "-" + a, case=case, arm=a)
         for case, order in (("N1", "AB"), ("N2", "BA"), ("N3", "AB")) for a in order]
TOKENS = ("prompt_tokens", "completion_tokens", "total_tokens")
TESTED = {"passed", "regression_failed", "native_failed", "independent_failed", "recheck_failed"}
REFUSALS = {"invalid_edit_json", "invalid_edit_fields", "no_change", "ambiguous_anchor",
            "missing_anchor", "compile_error", "outside_function", "protected_effect",
            "unknown_name", "invalid_citation"}
REPLIES = {"pick": {"action", "rank"}, "inspect": {"action", "rank", "reason"},
           "edit": {"action", "before", "replacement"}, "correct": {"action", "before", "replacement"}}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def parse(raw):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "duplicate field")
        return obj

    def reject(_):
        raise ValueError("non-finite value")

    return json.loads(raw, object_pairs_hook=unique, parse_constant=reject)


def digest(raw):
    return sha256(raw).hexdigest()


def fingerprint(obj):
    return digest(json.dumps(obj, sort_keys=True, separators=(",", ":"),
                             allow_nan=False, ensure_ascii=False).encode())


def valid(value, size=64):
    return type(value) is str and len(value) == size and re.fullmatch("[0-9a-f]+", value)


def integer(value, minimum=0):
    return type(value) is int and value >= minimum


def consume_id(value, used):
    require(type(value) is str and str(UUID(value, version=4)) == value and value not in used,
            "bad or repeated execution ID")
    used.add(value)


def load(root, expected):
    def read(name):
        path = root / name
        require(not path.is_symlink() and path.is_file(), "missing or linked evidence")
        return path.read_bytes()

    manifest = read("SHA256SUMS")
    require(expected is None or digest(manifest) == expected, "untrusted index")
    data = []
    checks = {}
    for name, line in zip(FILES, manifest.decode("ascii").splitlines(), strict=True):
        item = re.fullmatch(r"([0-9a-f]{64}) [ *](?:\./)?" + re.escape(name), line)
        raw = read(name)
        require(item and item[1] == digest(raw), "changed or out-of-order " + name)
        checks[name] = item[1]
        data.append(parse(raw))
    require(checks["plan.json"] == PLAN, "unregistered study")
    return (*data, checks["frozen.json"])


def check_proof(steps, used):
    require(type(steps) is list and len(steps) in (2, 3), "incomplete MCP evidence")
    for i, step in enumerate(steps):
        r = step["receipt"]
        require(set(step) == {"tool", "args_sha256", "result_sha256", "receipt"}
                and step["tool"] == ("read" if i else "search")
                and valid(step["args_sha256"]) and valid(step["result_sha256"])
                and set(r) == {"effect_id", "action_sha256", "elapsed_ns"}
                and re.fullmatch("sha256:[0-9a-f]{64}", r["action_sha256"])
                and integer(r["elapsed_ns"]), "invalid read proof")
        consume_id(r["effect_id"], used)


def checked_event(e, used):
    stage = e["stage"]
    key = "error" if "error" in e else "proof" if stage == "read" else "turn"
    require(set(e) == {"stage", "input_sha256", key} and valid(e["input_sha256"]), "event binding")
    if key == "proof":
        check_proof(e["proof"], used)
        return None
    if key == "error":
        m = e["error"]
        r = m["runtime"]
        require(set(m) == {"category", "runtime", "usage", "provider_ms"}
                and re.fullmatch("[a-z_]{1,50}", m["category"]) and type(r) is dict,
                "malformed error")
        if stage == "read":
            require(m == dict(category="unconfirmed_read", usage=None, provider_ms=None, runtime={}),
                    "invalid read error")
            return None
    else:
        turn = e["turn"]
        m, r = turn["metrics"], turn["runtime"]
        obs = m["local_inference"]
        require(valid(turn["prompt_sha256"]) and obs["done_reason"] == "stop"
                and obs["response_sha256"] == digest(turn["response"].encode())
                and re.fullmatch(r"\d+\.\d+\.\d+", obs["ollama_version"])
                and integer(obs["elapsed_ns"]) and obs["elapsed_ns"] < 2**53
                and integer(m["live_attempts"]) and m["live_attempts"] == 0
                and all(m[k] is None for k in ("estimated_micro_usd", "price_basis", "billed_cost"))
                and integer(m["provider_attempts"]) and integer(r["requests"])
                and m["provider_attempts"] == r["requests"] == 1
                and r["cleanup_confirmed"] is r["termination_confirmed"] is True
                and valid(r["session_sha256"]) and m["usage_source"] == "ollama"
                and m["usage"] is not None and integer(m["provider_ms"]), "unconfirmed model turn")
    if "session_sha256" in r:
        session = r["session_sha256"]
        require(valid(session) and session not in used, "invalid or repeated model session")
        used.add(session)
    require(stage in REPLIES and (m["provider_ms"] is None or integer(m["provider_ms"])),
            "invalid stage or timing")
    u = m["usage"]
    if u is not None:
        require(set(u) == set(TOKENS) and all(integer(u[k], 1) for k in TOKENS)
                and u["prompt_tokens"] + u["completion_tokens"] == u["total_tokens"] <= 8192
                and u["completion_tokens"] <= 256, "invalid usage")
    return m


def decision(row, task):
    """Follow returned actions to their recorded terminal state, without regenerating code."""
    prop = row["proposal"]
    matches = prop["matches"]
    require(type(matches) is list and len(matches) <= 3, "too many citations")
    identities = set()
    for c in matches:
        identity = c["path"], c["symbol"], c["function_start"]
        require(set(c) == {"path", "symbol", "function_start", "start", "end", "revision", "sha256"}
                and identity not in identities and c["path"] in task["readable"]
                and c["symbol"] and c["revision"] == task["parent"]["commit"] and valid(c["sha256"])
                and all(integer(c[k], 1) for k in ("function_start", "start", "end"))
                and c["function_start"] <= c["start"] <= c["end"], "unbound function")
        identities.add(identity)
    stream = iter(row["events"])
    reads, refused = [], []
    selected = None
    hybrid = row["arm"] == "B"

    error = None

    def take(stage):
        nonlocal error
        event = next(stream, None)
        require(event and event["stage"] == stage, "incorrect stage")
        error = event.get("error")
        if error is not None:
            return None
        answer = parse(event["turn"]["response"])
        require(type(answer) is dict and answer.keys() == REPLIES[stage]
                and all(type(s) is str for s in answer.values()), "invalid reply schema")
        return answer

    def finish(status):
        require(next(stream, None) is None, "extra event")
        expected = dict(status=status, matches=matches, selected=selected, reads=reads,
                        refusals=refused, patch_sha256=None, candidate_sha256=None)
        if status == "proposed":
            for k in ("patch_sha256", "candidate_sha256"):
                require(valid(prop[k]), "missing candidate digest")
                expected[k] = prop[k]
        require(fingerprint(expected) == fingerprint(prop), "proposal differs from trace")
        return status

    def rank(reply):
        r = reply["rank"]
        return int(r[0]) if re.fullmatch(r"[123](?:\.0)?", r) and int(r[0]) <= len(matches) else 0

    if not matches:
        return finish("no_matches")
    answer = take("pick")
    if not answer:
        return finish("unknown")
    if answer["action"] == "stop":
        return finish("stopped")
    chosen = rank(answer)
    if answer["action"] != "read" or not chosen:
        return finish("invalid_rank")
    for _ in range(2):
        if hybrid:
            event = next(stream, None)
            require(event and event["stage"] == "read", "missing read")
            if "error" in event:
                return finish("unknown")
        reads.append(chosen)
        if not hybrid:
            break
        answer = take("inspect")
        if not answer:
            return finish("unknown")
        if answer["action"] == "stop":
            return finish("stopped")
        if not answer["reason"].strip():
            return finish("invalid_decision")
        other = rank(answer)
        if answer["action"] == "edit" and other == chosen:
            break
        if answer["action"] != "read" or not other or other in reads:
            return finish("invalid_decision")
        chosen = other
    else:
        return finish("read_limit")

    selected = matches[chosen - 1]
    if selected["path"] != task["writable"]:
        return finish("off_scope")
    for stage in (("edit", "correct") if hybrid else ("edit",)):
        reply = take(stage)
        if reply is None:
            if (error["category"] not in ("output_truncated", "invalid_reply") or error["usage"] is None
                    or not all(error["runtime"].get(k) is True
                               for k in ("cleanup_confirmed", "termination_confirmed"))):
                return finish("unknown")
            refused.append(error["category"])
        elif reply == {"action": "stop", "before": "", "replacement": ""}:
            return finish("stopped")
        elif len(prop["refusals"]) > len(refused):
            reason = prop["refusals"][len(refused)]
            require(reason in REFUSALS, "invalid refusal")
            refused.append(reason)
        else:
            require(reply["action"] == "edit" and reply["before"].strip()
                    and reply["before"] != reply["replacement"], "invalid proposed edit")
            return finish("proposed")
    return finish("invalid")


def suites(rows, reference, backend, used):
    require(len(rows) == len(reference) == 2 and rows[0]["suite"] in ("regression", "native")
            and rows[1]["suite"] == "independent", "missing test suites")
    for run, expected in zip(rows, reference, strict=True):
        consume_id(run["run_id"], used)
        require(run["backend_digest"] == backend and all(run[k] == expected[k]
                for k in ("suite", "collection_sha256", "total")) and all(valid(run[k])
                for k in ("revision", "observed_sha256", "collection_sha256"))
                and all(integer(run[k]) for k in ("matched", "total", "duration_ms"))
                and 0 <= run["matched"] <= run["total"] > 0, "invalid test receipt")


def grade_status(row, status, grade, batch, fixed, backend, used):
    if status != "proposed":
        require(grade is None, "grade without candidate")
        return status
    action = fingerprint(dict(batch=batch, slot=row["slot"], proposal=row["proposal"],
                              scope="temporary_git_index_and_isolated_tests"))
    require(set(grade) == {"grant", "tree", "after", "clean"}
            and grade["grant"] == dict(action_sha256=action, by="scripted-evaluation", status="approved"),
            "approval not bound to candidate")
    first, clean = grade["after"], grade["clean"]
    if grade["tree"] is None:
        require(first == clean == [], "testing unapplied candidate")
        return "apply_failed"
    require(valid(grade["tree"], 40), "invalid applied tree")
    suites(first, fixed, backend, used)
    for run in first:
        if run["matched"] < run["total"]:
            require(clean == [], "retesting unsuccessful candidate")
            return run["suite"] + "_failed"
    suites(clean, fixed, backend, used)

    def comparison(tests):
        return [{k: v for k, v in r.items() if k not in ("duration_ms", "run_id")} for r in tests]

    return "passed" if comparison(first) == comparison(clean) else "recheck_failed"


def derive(plan, frozen, batch, grades):
    protocol, controls = plan["protocol"], plan["controls"]
    tasks = {c["key"]: c for c in protocol["cases"]}
    backend = protocol["backend_digest"]
    require(frozen["plan_sha256"] == PLAN and protocol["schedule"] == SLOTS
            and controls.keys() == tasks.keys() == {"N1", "N2", "N3"}, "different study")
    used, rows = set(), []
    for pair in controls.values():
        for side in ("parent", "fixed"):
            suites(pair[side], pair["fixed"], backend, used)
            require(all((t["matched"] == t["total"]) == (side == "fixed") for t in pair[side]),
                    "control failed")
    for slot, row, grade in zip(SLOTS, frozen["rows"], grades, strict=True):
        key = slot["case"]
        events = row["events"]
        require(row["arm"] == slot["arm"] and row["slot"] == slot and type(events) is list
                and len(events) <= 7 and integer(row["elapsed_ms"]), "incorrect slot")
        calls = [m for e in events if (m := checked_event(e, used)) is not None]
        known = [m["usage"] for m in calls if m["usage"] is not None]
        times = [m["provider_ms"] for m in calls if m["provider_ms"] is not None]
        require(len(calls) <= 5 and sum(times) <= row["elapsed_ms"], "turn or latency bound")
        state = decision(row, tasks[key])
        status = grade_status(row, state, grade, batch, controls[key]["fixed"], backend, used)
        tests = grade["after"] + grade["clean"] if grade else []
        rows.append(dict(slot, status=status, attempts=len(calls), confirmed=len(known),
                         usage={k: sum(u[k] for u in known) if known else None for k in TOKENS},
                         provider_ms=sum(times) if times else None, elapsed_ms=row["elapsed_ms"],
                         reads=len(row["proposal"]["reads"]),
                         corrections=sum(e["stage"] == "correct" for e in events),
                         mcp_calls=sum(len(e.get("proof", [])) for e in events),
                         test_ms=sum(t["duration_ms"] for t in tests)))
    return rows


def summarize(rows):
    arms = {}
    for name in "AB":
        sample = [r for r in rows if r["arm"] == name]
        outcomes = Counter(r["status"] for r in sample)
        totals = {k: sum(r[k] for r in sample) for k in
                  ("confirmed", "attempts", "elapsed_ms", "test_ms", "mcp_calls", "corrections")}
        arms[name] = dict(denominator=len(sample), passed=outcomes["passed"], statuses=dict(outcomes),
                          known_tokens=sum(r["usage"]["total_tokens"] or 0 for r in sample),
                          complete=totals["confirmed"] == totals["attempts"], **totals)
    grid = dict(AB=0, A=0, B=0, neither=0)
    valid_pairs = 0
    for first, second in zip(rows[::2], rows[1::2], strict=True):
        pair = first, second
        winners = sorted(r["arm"] for r in pair if r["status"] == "passed")
        grid["".join(winners) or "neither"] += 1
        valid_pairs += all(r["status"] in TESTED for r in pair)
    return dict(arms=arms, grid=grid, valid_pairs=valid_pairs, paid_calls=0)


def check(root, index_sha256=None):
    try:
        plan, frozen, report, batch = load(root, index_sha256)
        require(report["batch_sha256"] == batch, "different frozen batch")
        rows = derive(plan, frozen, batch, report["grades"])
        require(fingerprint(report["rows"]) == fingerprint(rows), "slot counters differ")
        summary = summarize(rows)
        require(fingerprint(report["summary"]) == fingerprint(summary), "summary differs")
        return summary
    except (KeyError, AttributeError, TypeError, IndexError, RecursionError) as error:
        raise ValueError("malformed study data") from error


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--index-sha256", help="trusted SHA-256 of the three-file checksum manifest")
    args = parser.parse_args()
    try:
        print(json.dumps(check(Path(__file__).resolve().parent, args.index_sha256), indent=2, allow_nan=False))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Audit failed: {exc}\n")
