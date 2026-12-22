"""Independent R4-06 receipt audit. No model, checkout, AetherOS import or execution of edits.

The R4-05 protocol is pinned here. Supply the trusted SHA256SUMS digest separately
to authenticate the results. Source reconstruction still needs the full verifier.
"""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
from uuid import UUID

PROTOCOL = "ca8ff619b45a3a895800c638dbc41487e302403736fab8ce22c316506d76c146"
SUPPLEMENT = "d29954a177c0af9e34cac7f61561a8ea08caa6544fddb11348d62909edfb68bb"
FILES = ("protocol.json", "frozen.json", "report.json")
# Public single-file scope and native / independent denominators from admission.
CASES = {"H1": ("lists.py", 8, 6), "H2": ("filesize.py", 76, 9), "D1": ("cli.py", 6, 7),
         "D2": ("cli.py", 4, 7), "C1": ("core.py", 170, 7)}
GRADED = {"passed", "native_failed", "independent_failed", "recheck_failed"}
USAGE = ("prompt_tokens", "completion_tokens", "total_tokens")


def expect(ok, message):
    if not ok:
        raise ValueError(message)


def raw_hash(data):
    return sha256(data).hexdigest()


def fingerprint(obj):
    text = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return raw_hash(text.encode())


def is_hash(value, width=64):
    return isinstance(value, str) and len(value) == width and re.fullmatch("[a-f0-9]+", value)


def number(value, low=0):
    return type(value) is int and value >= low


def parse(raw):
    def unique(items):
        obj = dict(items)
        expect(len(items) == len(obj), "duplicate JSON field")
        return obj

    def bad(_):
        raise ValueError("invalid JSON number")

    return json.loads(raw, object_pairs_hook=unique, parse_constant=bad)


def load(root, index_sha256, expected):
    def read(name):
        path = root / name
        expect(path.is_file() and not path.is_symlink(), "missing or linked " + name)
        return path.read_bytes()

    index = read("SHA256SUMS")
    if index_sha256 is not None:
        expect(raw_hash(index) == index_sha256, "unexpected checksum index")
    files = {}
    for line in index.decode("ascii").splitlines():
        match = re.fullmatch(r"([a-f0-9]{64}) [ *](?:\./)?([a-z]+\.json)", line)
        expect(match and match[2] in FILES and match[2] not in files, "invalid checksum entry")
        data = read(match[2])
        expect(raw_hash(data) == match[1], "changed " + match[2])
        files[match[2]] = data
    expect(set(files) == set(FILES) and raw_hash(files[FILES[0]]) == expected, "protocol or file set")
    return [parse(files[name]) for name in FILES], raw_hash(files["frozen.json"])


def answer(turn):
    try:
        obj = parse(turn["response"])
    except ValueError:  # A malformed answer still consumed its turn and tokens.
        return {}
    return obj if isinstance(obj, dict) and all(type(v) is str for v in obj.values()) else {}


def totals(turns):
    return {name: sum(t["metrics"]["usage"][name] for t in turns) for name in USAGE}


def meter(turns, prop, elapsed, seen, limits):
    sessions, latency = [], 0
    for turn in turns:
        m, runtime = turn["metrics"], turn["runtime"]
        ident = runtime["session_sha256"]
        expect(is_hash(ident) and ident not in seen, "invalid or repeated model session")
        seen.add(ident)
        sessions.append(ident)
        counts = m["usage"]
        expect(is_hash(turn["prompt_sha256"]) and number(m["provider_ms"])
               and m["local_inference"]["response_sha256"] == raw_hash(turn["response"].encode())
               and m["usage_source"] == "ollama" and m["live_attempts"] == 0
               and m["provider_attempts"] == runtime["requests"] == 1
               and runtime["cleanup_confirmed"] is runtime["termination_confirmed"] is True,
               "unconfirmed local model turn")
        expect(all(number(counts[k], 1) for k in USAGE)
               and counts["completion_tokens"] <= limits["per_turn_output_tokens"]
               and counts["prompt_tokens"] + counts["completion_tokens"] == counts["total_tokens"] <= 8192,
               "invalid token count")
        latency += m["provider_ms"]
    observed = dict(calls=len(turns), sessions=sessions, provider_ms=latency, usage=totals(turns),
                    elapsed_ms=elapsed)
    expect(number(elapsed) and latency <= elapsed <= limits["wall_seconds"] * 1000
           and len(turns) <= limits["turns"] and number(prop["evidence_bytes"])
           and prop["evidence_bytes"] <= limits["source_bytes_including_repeats"]
           and fingerprint(observed) == fingerprint({k: prop[k] for k in observed}),
           "proposal usage or budget")
    return dict(calls=len(turns), tokens=observed["usage"]["total_tokens"], elapsed_ms=elapsed)


def selection(trace, prop, task, policy):
    """Check the recorded decisions without running a search or evaluating generated code."""
    arm = prop["arm"]
    decision = prop["location"]
    if "turns" in trace:
        turns = trace["turns"]
        expect(arm == "B" and set(trace) == {"turns", "elapsed_ms", "ledger_sha256"}
               and 1 <= len(turns) <= 3 and decision["status"] == "invalid"
               and decision["citation"] is None
               and (trace["ledger_sha256"] is None if len(turns) == 1 else is_hash(trace["ledger_sha256"])),
               "invalid rejected transcript")
        return turns, "invalid"

    expect(set(trace) == {"location", "editor", "elapsed_ms"}, "unexpected transcript")
    loc, matches = trace["location"], decision["matches"]
    expect(len(matches) <= 3 and all(m["path"] in task["readable"]
           and m["revision"] == prop["revision"] and is_hash(m["sha256"]) for m in matches),
           "unregistered search result")
    citation = None
    status = "stopped"
    if arm == "A":
        expect((loc is None) == (not matches), "unexpected fixed turn")
        turns = [] if loc is None else [loc]
        if turns:
            reply = answer(loc)
            status = "invalid"
            if set(reply) == {"action", "rank", "reason"} and reply["reason"].strip():
                rank = reply["rank"]
                if reply["action"] == "stop" and rank == "0":
                    status = "stopped"
                elif (reply["action"] == "select" and re.fullmatch(r"[123](?:\.0)?", rank)
                      and int(rank[0]) <= len(matches)):
                    citation = matches[int(rank[0]) - 1]
    else:
        steps = loc["steps"]
        turns = [s["turn"] for s in steps]
        actions = [answer(t).get("action") for t in turns]
        expect(actions == [s["action"] for s in steps] and actions in (
            ["stop"], ["search"], ["search", "stop"], ["search", "read", "stop"],
            ["search", "read", "select"]), "unsupported autonomous trajectory")
        expect(loc["mode"] == "local_read_only" and loc["paid_calls"] == 0
               and loc["index_revision"] == prop["index_revision"]
               and loc["model"] == policy["model"] and loc["mcp_image"] == policy["mcp_image"]
               and raw_hash(loc["issue"].encode()) == task["issue_sha256"]
               and fingerprint(loc["usage"]) == fingerprint(totals(turns))
               and matches == steps[0].get("matches", []) and bool(matches) == (len(steps) > 1),
               "autonomous retrieval drift")
        for step, prompt in zip(steps, ("query", "rank", "select")):
            expect(step["system_sha256"] == raw_hash(policy["prompts"][prompt].encode())
                   and ("mcp" in step) == (step["action"] in {"search", "read"}), "tool sequence")
        if len(steps) == 3:
            rank = steps[1]["rank"]
            expect(number(rank, 1) and rank <= len(matches)
                   and answer(turns[1]).get("rank", "").strip() in (str(rank), f"{rank}.0"),
                   "unread rank")
            chosen = dict(matches[rank - 1])
            expect(chosen.pop("rank") == rank and chosen == steps[1]["citation"], "unread citation")
            if actions[-1] == "select":
                citation = chosen
        expect(loc["citation"] == citation and loc["status"] == ("selected" if citation else "stopped"),
               "locator status drift")

    if citation:
        target = CASES[task["case"]][0]
        status = "selected" if citation["path"].endswith("/" + target) else "off_scope"
    expect(decision["citation"] == citation and decision["status"] == status, "wrong location")
    return turns, status


def proposal(record, task, policy, sessions, indexes):
    prop, trace = record["proposal"], record["trace"]
    index = prop["index_revision"]
    expect(prop["arm"] == record["slot"]["arm"] and prop["revision"] == task["parent"]["commit"]
           and prop["issue_sha256"] == task["issue_sha256"] and prop["trace_sha256"] == fingerprint(trace)
           and is_hash(index) and indexes.setdefault(task["case"], index) == index, "proposal binding")
    turns, status = selection(trace, prop, task, policy)
    editor = trace.get("editor")
    located = status == "selected"
    expect(located == (editor is not None) and prop["located"] is located, "unjustified editor")
    if located:
        turns.append(editor)
        edit = answer(editor)
        if edit == {"action": "stop", "before": "", "replacement": ""}:
            status = "stopped"
        elif prop["patch_sha256"] is None:
            status = "invalid"
        else:
            expect(set(edit) == {"action", "before", "replacement"} and edit["action"] == "edit"
                   and edit["before"].strip() and edit["before"] != edit["replacement"],
                   "empty or malformed edit")
            status = "proposed"
    for name in ("patch_sha256", "candidate_sha256"):
        expect(is_hash(prop[name]) if status == "proposed" else prop[name] is None, "candidate digest")
    expect(prop["status"] == status, "inconsistent proposal status")
    return meter(turns, prop, trace["elapsed_ms"], sessions, policy["limits"])


def outcome(receipt, task, prop, runs):
    key = task["case"]
    expect(receipt["key"] == key and receipt["parent"] == task["parent"]["commit"]
           and receipt["parent_tree"] == task["parent"]["tree"]
           and receipt["candidate_sha256"] == prop["candidate_sha256"]
           and receipt["patch_sha256"] == prop["patch_sha256"], "unrelated grade")
    tree = receipt["candidate_tree"]
    if receipt["applied"] is False:
        expect(tree is None and receipt["after"] == receipt["clean"] == [], "unapplied tests")
        return "invalid"
    expect(receipt["applied"] is True and is_hash(tree, 40) and tree != receipt["parent_tree"],
           "candidate tree missing")
    results = []
    for phase in ("after", "clean"):
        observations = receipt[phase]
        if phase == "clean" and observations == []:
            break
        stable = []
        for obs, suite, size in zip(observations, ("native", "independent"), CASES[key][1:], strict=True):
            item = dict(obs)
            ident = item.pop("run_id")
            expect(ident not in runs and UUID(ident).version == 4 and str(UUID(ident)) == ident,
                   "invalid or reused test ID")
            runs.add(ident)
            expect(number(item.pop("duration_ms")) and item["suite"] == suite
                   and number(item["total"]) and item["total"] == size
                   and number(item["matched"]) and item["matched"] <= size
                   and all(is_hash(item[name]) for name in ("observed_sha256", "backend_digest", "revision"))
                   and (suite != "native" or is_hash(item["collection_sha256"])), "bad test observation")
            stable.append(item)
        results.append(stable)
    for test in results[0]:
        if test["matched"] < test["total"]:
            expect(len(results) == 1, "unexpected retry after failure")
            return test["suite"] + "_failed"
    if len(results) != 2 or fingerprint(results[0]) != fingerprint(results[1]):
        return "recheck_failed"
    return "passed"


def derive(policy, frozen, batch, grades, *, supplement=False):
    tasks = {t["case"]: t for t in policy["tasks"]}
    sessions, runs, indexes, rows = set(), set(), {}, []
    generation_halted = grading_halted = False
    for slot, record, grade in zip(policy["schedule"], frozen["results"], grades, strict=True):
        expect(slot == record["slot"], "wrong schedule")
        task = tasks[slot["case"]]
        if "status" in record:
            status = record["status"]
            expect(grade is None and status in {"unknown", "missing"}, "unstarted grade")
            if status == "unknown":
                expect(not generation_halted and set(record) == {"slot", "status", "partial"}
                       and (not supplement or "failure.json" in record["partial"])
                       and all(is_hash(h) for h in record["partial"].values()), "invalid interruption")
            else:
                expect(not supplement and set(record) == {"slot", "status"}, "invalid missing slot")
            generation_halted = not supplement
            rows.append(dict(slot, status=status, located=False, applied=False,
                             calls=None, tokens=None, elapsed_ms=None))
            continue
        expect(not generation_halted and set(record) == {"slot", "trace", "proposal"},
               "unauthorized continuation")
        usage = proposal(record, task, policy, sessions, indexes)
        prop = record["proposal"]
        status, applied = prop["status"], False
        if status != "proposed":
            expect(grade is None, "tests without a proposal")
        elif grade == {"unconfirmed": "not_dispatched"}:
            expect(not supplement, "undispatched supplemental test")
            status, grading_halted = "unknown", True
        else:
            action = fingerprint(dict(batch=batch, slot=slot, proposal=prop,
                                      scope="temporary_git_index_and_isolated_tests"))
            expect(not grading_halted and grade["approval"] == dict(action_sha256=action,
                   by="scripted-evaluation", status="approved"), "unapproved tests")
            receipt = grade["receipt"]
            if receipt is None:
                if supplement:
                    expect(set(grade) == {"approval", "receipt", "error"}
                           and grade["error"] in ("timeout", "execution_error"),
                           "supplemental error not recorded")
                else:
                    expect(set(grade) == {"approval", "receipt"}, "unexpected error fields")
                status, grading_halted = "unknown", not supplement
            else:
                expect(set(grade) == {"approval", "receipt"}, "unexpected grade fields")
                status = outcome(receipt, task, prop, runs)
                expect(status == receipt["status"], "wrong test verdict")
                applied = receipt["applied"]
        rows.append(dict(slot, status=status, located=prop["located"], applied=applied, **usage))
    expect(any(row["status"] != "missing" for row in rows), "empty ledger")
    return rows


def aggregate(rows):
    counts = Counter(r["status"] for r in rows)
    stats = dict(denominator=len(rows), statuses=dict(counts), passed=counts["passed"],
                 located=sum(r["located"] for r in rows), applied=sum(r["applied"] for r in rows),
                 observed={}, missing={})
    for key in ("calls", "tokens", "elapsed_ms"):
        known = [r[key] for r in rows if r[key] is not None]
        stats["missing"][key] = [r["id"] for r in rows if r[key] is None]
        stats["observed"][key] = sum(known) if known else None
        stats[key] = None if stats["missing"][key] else sum(known)
    return stats


def summary(rows):
    arms = {arm: aggregate([r for r in rows if r["arm"] == arm]) for arm in "AB"}
    pairs = []
    for case in dict.fromkeys(r["case"] for r in rows):
        verdicts = {r["arm"]: r["status"] for r in rows if r["case"] == case}
        solved = "".join(arm for arm in "AB" if verdicts[arm] == "passed")
        cell = {"": "neither", "A": "only_A", "B": "only_B", "AB": "both"}[solved]
        pairs.append(dict(case=case, **verdicts, cell=cell, valid=set(verdicts.values()) <= GRADED))

    def grid(group):
        cells = Counter(p["cell"] for p in group)
        return {key: cells[key] for key in ("both", "only_A", "only_B", "neither")}

    valid = [p for p in pairs if p["valid"]]
    gain = arms["B"]["passed"] - arms["A"]["passed"]
    return dict(denominator=len(pairs), arms=arms, pairs=pairs, valid_pairs=len(valid),
                valid_grid=grid(valid), fixed_grid=grid(pairs), gain=gain,
                percentage_points=100 * gain / len(pairs))


def check(root: Path, index_sha256=None, *, supplement=False) -> dict:
    """Verify all published observations and return the recomputed paired summary."""
    try:
        expect(type(supplement) is bool, "select exactly one evaluation mode")
        expected = SUPPLEMENT if supplement else PROTOCOL
        (policy, frozen, report), batch = load(root, index_sha256, expected)
        if supplement:
            expect(policy["version"] == "R4-06.1" and "supplement" in policy
                   and policy["metrics"]["interruption"] == "seal_failed_slot_continue_without_retry",
                   "wrong supplemental policy")
        expect(fingerprint(frozen["policy"]) == fingerprint(policy)
               and report["batch_sha256"] == batch, "batch changed")
        rows = derive(policy, frozen, batch, report["grades"], supplement=supplement)
        expect(fingerprint(rows) == fingerprint(report["rows"]), "wrong slot rows")
        by_repo = {}
        for task in policy["tasks"]:
            group = by_repo.setdefault(task["repo"], [])
            group.extend(r for r in rows if r["case"] == task["case"])
        result = dict(summary(rows), pilot=False,
                      by_repo={repo: summary(group) for repo, group in by_repo.items()})
        expect(fingerprint(result) == fingerprint(report["summary"]), "wrong summary")
        return result
    except (AttributeError, IndexError, KeyError, TypeError) as exc:
        raise ValueError("malformed R4-06 evidence") from exc


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index-sha256", help="approved SHA-256 of SHA256SUMS")
    parser.add_argument("--supplement", action="store_true",
                        help="audit the separate independent-slot batch in supplement/")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    if args.supplement:
        root = root / "supplement"
    try:
        print(json.dumps(check(root, args.index_sha256, supplement=args.supplement), indent=2))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Audit failed: {exc}\n")
