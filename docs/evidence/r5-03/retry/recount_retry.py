"""R5-03.2 and R5-03.4 independent counts. Python standard library only, no model or patch execution.

Use the sibling R5-03.1 audit to validate the fixed population, archived
locations and withheld labels. For the independent set, verify the fresh
location receipts and separate registration. Count shared receipts by payload and occurrence.
"""

from collections import Counter
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SPEC = spec_from_file_location("parent_recount", ROOT.parent / "recount.py")
base = module_from_spec(SPEC)
SPEC.loader.exec_module(base)
read, check, digest = base.read, base.check, base.digest
MODES = ("rules", "ordered", "guided")
SEARCH = ("rules", "guided", "adaptive")
USAGE = ("requests", "tokens", "completion", "model_ms")
KEYS = (
    *USAGE,
    "tasks",
    "edits",
    "executions",
    "written",
    "written_runs",
    "selected",
    "rule",
    "routes",
    "invalid_routes",
    "predictions",
    "matched",
    "public",
    "passed",
    "corrected_public",
    "corrected_hidden",
    "coverage",
    "first_passes",
    "paid_calls",
)


def _failed(values, expected):
    return {
        i for i, (x, y) in enumerate(zip(values, expected, strict=True)) if digest(x) != digest(y)
    }


def _effect(row, call, ticket, original):
    check(call is not None, "missing execution")
    obs = call["observed"]
    check(base.complete(obs, len(ticket["inputs"])) is row["executed"], "incomplete trace")
    if not row["executed"]:
        check(row["status"] == "inconclusive", "missing result")
        return None
    check(digest(obs) == digest(row["observed"]), "modified trace")
    bad = _failed([x["value"] for x in obs], ticket["expected"])
    new = bad - original
    fixed = original - bad
    facts = row["feedback"]
    check(
        facts["failed"] == sorted(bad)
        and facts["regressed"] == sorted(new)
        and facts["repaired"] == sorted(fixed)
        and row["status"] == ("failed" if bad else "public_pass"),
        "outcome",
    )
    return "regression" if new else "all" if not bad else "partial" if fixed else "none"


def _source(row, name, i):
    route = row["route"]
    if route is not None:
        check(name == "guided" and i > 0, "unregistered choice")
        items = route["offered"]
        check(1 <= len(items) <= 8, "menu length")
        labels = {f"M{j}": v for j, v in enumerate(items, 1)}
        if route["pick"] != "write":
            chosen = labels.get(route["pick"])
            check(
                chosen
                and not route["error"]
                and all(chosen[k] == row.get(k) for k in ("at", "kind", "syntax")),
                "unoffered intervention",
            )
            return "selected"
    if name == "adaptive" and i == 1 and row["turn"] is None:
        return "rule"
    if name == "rules" or (name == "ordered" and row["turn"] is None and i > 0):
        return "rule"
    return "written"


def _progress(rows, i, ticket):
    row = rows[i]
    if "movement" in row:
        move = row["movement"]
        check(
            row["executed"]
            and row["status"] == "failed"
            and row["origin"] != "selected"
            and "continued" not in row
            and not row["feedback"]["regressed"]
            and move["cases"]
            and move["cases"] == row["feedback"]["failed"]
            and move["source"] == row["at"] != move["to"]
            and all(
                ticket["actual"][j][0] == "error"
                and ticket["actual"][j] == row["observed"][j]["value"]
                for j in move["cases"]
            ),
            "exception movement",
        )
    if "continued" in row:
        prev = rows[i - 1] if i else {}
        check(
            prev.get("movement")
            and prev["movement"]["to"] == row.get("at")
            and row["origin"] == prev["origin"]
            and row["continued"] == prev["patch"]
            and row["continued"] != row.get("patch"),
            "different continuation",
        )


def inspect(entry, ticket, policy, modes=MODES):
    cache = {}
    physical = Counter(dict.fromkeys((*USAGE, "reused"), 0))
    original = _failed(ticket["actual"], ticket["expected"])
    ledger = []
    groups = {}
    calls = iter(entry["calls"])
    check(set(entry["arms"]) == set(modes) and original, "missing mode or no failure")
    for name, arm in entry["arms"].items():
        rows = arm["attempts"]
        seen = set()
        sequence = Counter()
        stats = Counter(tasks=1)
        groups[name] = stats
        had_failure = stopped = passed = False
        for i, row in enumerate(rows):
            check(not stopped and row["stage"] == ("edit" if i == 0 else "correct"), "order")
            origin = _source(row, name, i)
            route = row["route"]
            if modes == SEARCH:
                _progress(rows, i, ticket)
            check(
                (row["turn"] is not None) == (origin == "written") and origin == row["origin"],
                "attribution",
            )
            stats["edits"] += 1
            stats[origin] += 1
            if route is not None:
                stats["routes"] += 1
                stats["invalid_routes"] += int(bool(route["error"]))
            for turn in (route and route["turn"], row["turn"]):
                if turn is None:
                    continue
                tokens, output, ms = base.check_turn(turn, policy, seen)
                charge = dict(requests=1, tokens=tokens, completion=output, model_ms=ms)
                stats.update(charge)
                key = turn["request_sha256"]
                sequence[key] += 1
                slot = key, sequence[key]
                reused = modes == MODES and slot in cache
                if reused:
                    check(cache[slot] == turn["sha256"], "different shared reply")
                    physical["reused"] += 1
                else:
                    cache[slot] = turn["sha256"]
                    physical.update(charge)
                ledger.append(dict(mode=name, request=key, receipt=turn["sha256"], reused=reused))
            if not row.get("patch"):
                check(
                    origin == "written"
                    and row["executed"] is False
                    and row["status"] == "rejected",
                    "invalid rejection",
                )
                continue
            effect = _effect(row, next(calls, None), ticket, original)
            if effect is None:
                stopped = True
                continue
            stats["executions"] += 1
            stats["written_runs"] += int(origin == "written")
            if route:
                check(route["outcome"] == effect, "prediction audit")
                if route["prediction"]:
                    stats["predictions"] += 1
                    stats["matched"] += int(route["prediction"] == effect)
            passed = stopped = effect == "all"
            had_failure |= not passed
        check(
            stats["edits"] <= policy["edits"]
            and stats["routes"] <= policy["routes"]
            and (name == "rules" or not rows or stopped or stats["edits"] == policy["edits"])
            and passed == bool(arm["program"]) == bool(arm["modules"]),
            "budget or submission",
        )
        stats.update(
            public=int(passed),
            coverage=int(bool(stats["executions"])),
            corrected_public=int(had_failure and passed),
        )
    check(
        next(calls, None) is None and digest(ledger) == digest(entry["ledger"]),
        "execution or call ledger",
    )
    if modes == MODES:
        a, b = (entry["arms"][k]["attempts"][:1] for k in ("ordered", "guided"))
        check(
            digest(a) == digest(b) and bool(a) == (entry["session"] is not None),
            "unpaired first draft",
        )
    else:
        for name in ("guided", "adaptive"):
            check(
                bool(entry["arms"][name]["attempts"]) == (entry["session"] is not None),
                "missing draft",
            )
        check(len({r["receipt"] for r in ledger}) == len(ledger), "reused reply")
    return groups, physical


def _holdout(folder, policy, scope="holdout"):
    path = folder.parent / scope
    declared, plan, data, answer = (
        read(path / (f + ".json")) for f in ("policy", "plan", "public", "controls")
    )
    earlier = folder.parent / "holdout"
    identity = read(earlier / "policy.json")
    exclusions = dict(identity["exclusions"])
    if scope == "search":
        previous = read(earlier / "public.json")
        check(
            declared["inherited"] == digest(identity)
            and declared["exclude"] == digest(previous)
            and declared["model"] == policy["model"]["pin"]
            and declared["edits"] == policy["edits"]
            and declared["retries"] == 0
            and declared["per_repo"] == identity["per_repo"]
            and declared["size"] == identity["size"]
            and declared["arms"] == list(SEARCH)
            and declared["version"] == "R5-03.4",
            "search policy",
        )
        exclusions["first"] = declared["exclude"]
    check(
        digest(policy) == identity["inherited"]
        and digest(read(folder.parent / "policy.json")) == policy["inherited"]
        and policy["version"] == identity["strategy"]
        and digest(declared) == plan["policy"]
        and digest(data) == plan["public"]
        and digest(answer) == data["commitment"]
        and data["scope"] == plan["scope"] == "blind"
        and identity["size"] == len(data["tickets"]) == 10,
        "independent registration",
    )
    tasks = list(data["tickets"].values())
    repos = Counter(t["repo"] for t in tasks)
    check(len(repos) >= 3 and max(repos.values()) <= identity["per_repo"] == 4, "source balance")
    for old, receipt in exclusions.items():
        prior = read(
            earlier / "public.json"
            if old == "first"
            else folder.parent.parent / "r5-02" / old / "public.json"
        )
        check(digest(prior) == receipt, "earlier tickets")
        for key in ("parent", "issue"):
            ids = {t[key] for t in tasks}
            check(
                len(ids) == len(tasks)
                and ids.isdisjoint(t[key] for t in prior["tickets"].values()),
                "prior overlap",
            )
    for k, t in data["tickets"].items():
        ctrl = answer["controls"][k]
        base.partition(t, ctrl)
        changed = _failed(ctrl["before"], ctrl["after"])
        check(
            len(ctrl["hidden"]) >= 5
            and changed.intersection(ctrl["hidden"])
            and set(ctrl["hidden"]) - changed
            and changed.intersection(ctrl["public"]) == {0, 1, 2},
            "missing contrast",
        )
    return path, plan, identity["size"], data, answer, None, identity


def _position(item, t, target, identity):
    location = item["location"]
    probes, index = location["probes"], location["choice"]
    encoder = item["encoder"]
    check(
        encoder["profile"] == identity["encoder"]
        and encoder["query"] == sha256(t["issue"].encode()).hexdigest()
        and len(probes) == target["probes"] <= identity["probes"]
        and len(item["search_calls"]) <= identity["probes"]
        and target["editable"] is item["editable"]
        and type(item["editable"]) is bool
        and target["reproduced"] is (index is not None),
        "search receipt",
    )
    matches = [n for n, probe in enumerate(probes) if probe.get("matched") is True]
    check(
        digest(location["matches"]) == digest(matches)
        and all(
            digest([a["value"] for a in probes[n]["observations"]]) == digest(t["actual"])
            for n in matches
        )
        and location["ambiguous"] is (bool(matches) and index is None)
        and (location["reason"] == "ambiguous") == location["ambiguous"]
        and type(location["unseen_peers"]) is int
        and location["unseen_peers"] >= 0,
        "ambiguous or mismatched probe",
    )
    if index is None:
        check(not item["editable"], "invented edit location")
        return None, None
    check(type(index) is int and 0 <= index < len(probes), "probe index")
    match = probes[index]
    check(
        match["matched"] is True
        and digest([a["value"] for a in match["observations"]]) == digest(t["actual"]),
        "reproduction",
    )
    return match["sites"]["A"], match if item["editable"] else None


def _inputs(scope, folder, policy):
    if scope in ("holdout", "search"):
        return _holdout(folder, policy, scope)
    base.recount(scope, folder.parent)
    old, n = base.COHORTS[scope]
    previous = folder.parent.parent / "r5-02" / old
    earlier = folder.parent / scope
    data, answer = (read(previous / (f + ".json")) for f in ("public", "controls"))
    hits, prior = (read(earlier / (f + ".json")) for f in ("locations", "plan"))
    path = folder / scope
    plan = read(path / "plan.json")
    check(
        policy["inherited"] == prior["policy"]
        and policy["arms"] == list(MODES)
        and digest(policy) == plan["policy"]
        and digest(prior) == plan["inherited"]
        and scope == plan["scope"],
        "regression registration",
    )
    return path, plan, n, data, answer, hits, None


def recount(scope, folder=ROOT):
    policy = read(folder / "policy.json")
    path, plan, n, data, answer, hits, identity = _inputs(scope, folder, policy)
    batch, report, native = (read(path / (f + ".json")) for f in ("frozen", "report", "native"))
    ids = [f"F{i:02}" for i in range(1, n + 1)]
    modes = SEARCH if scope == "search" else MODES
    primary = modes[-1]
    sessions = set()
    check(
        policy["arms"] == list(MODES)
        and scope == report.get("scope", scope if identity else None)
        and digest(plan) == batch["registration"]
        and digest(batch["records"]) == batch["seal"]
        and digest(batch) == report["batch"] == native["batch"]
        and ids
        == plan["tasks"]
        == list(data["tickets"])
        == list(answer["tasks"])
        == list(answer["controls"])
        == list(batch["records"])
        == list(report["tasks"])
        == list(native["tasks"]),
        "registration",
    )
    totals = {name: Counter() for name in modes}
    pairs = {
        name: {"both": [], primary + "_only": [], "other_only": [], "neither": []}
        for name in modes[:-1]
    }
    physical = Counter()
    submitted = []
    observed = {}
    for i, k in enumerate(ids):
        item = batch["records"][k]
        t = data["tickets"][k]
        task = answer["tasks"][k]
        target = report["tasks"][k]
        if identity:
            site, hit = _position(item, t, target, identity)
        else:
            hit = hits[k]
            site = hit["sites"]["A"] if hit else None
        located = bool(
            site
            and site["path"] == task["path"]
            and site["revision"] == task["parent"]
            and site["start"] == task["lines"][0]
            and site["symbol"].split(".")[-1] == task["symbol"]
        )
        if item["session"]:
            sid = item["session"]["session_sha256"]
            check(sid not in sessions, "reused session")
            sessions.add(sid)
        expected_order = (
            list(modes[i % 3 :] + modes[: i % 3])
            if modes == SEARCH
            else ["rules", *MODES[1:][:: (-1 if i % 2 else 1)]]
        )
        check(
            item["key"] == k == task["id"]
            and target["repo"] == task["repo"]
            and task["repo"].split("/")[-1] == t["repo"]
            and target["target"] == task["qualified"]
            and task["parent"] == t["parent"]
            and target["located"] is located
            and item["ticket"] == digest(t)
            and item["hit"] == digest(hit)
            and (item["session"] is not None) == bool(hit)
            and (
                not hit
                or (
                    item["session"]["exited"] is True
                    and item["session"]["removed"] is True
                    and item["session"]["version"] == policy["runtime"]
                    and item["session"]["arm"] == policy["model"]["arm"]
                )
            )
            and list(item["arms"]) == plan["order"][k] == expected_order,
            "pairing",
        )
        arms, used = inspect(item, t, policy, modes)
        physical.update(used)
        for name, m in arms.items():
            if m["public"]:
                if k not in submitted:
                    submitted.append(k)
                if located:
                    values = report["observations"][k][name]
                    observed.setdefault(k, {})[name] = values
                    m["passed"] = int(base.held(values, answer["controls"][k]))
                m["upstream"] = int(base.upstream(native["results"][k]["groups"], name))
            source = item["arms"][name]["attempts"][-1]["origin"] if m["public"] else None
            m["corrected_hidden"] = m["passed"] * m["corrected_public"]
            m["first_passes"] = int(m["passed"] and m["edits"] == 1)
            if m["passed"]:
                m[source + "_passes"] += 1
            case = target["arms"][name]
            rows = item["arms"][name]["attempts"]
            if not site:
                expected = "no_location"
            elif not located:
                expected = "wrong_location"
            elif not rows:
                expected = "no_option" if hit else "no_anchor"
            elif m["public"]:
                expected = "passed" if m["passed"] else "hidden_failed"
            else:
                expected = rows[-1]["status"]
            check(
                case["status"] == expected
                and case["origin"] == source
                and case["passed"] is bool(m["passed"])
                and case["public"] is bool(m["public"])
                and (case["status"] == "passed") == bool(m["passed"])
                and (native["tasks"][k][name] == "passed") == bool(m["upstream"])
                and all(case[f] == m[f] for f in KEYS if f in case),
                "individual results",
            )
            totals[name].update(m)
        for name, groups in pairs.items():
            a, b = arms[primary]["passed"], arms[name]["passed"]
            groups[
                "both" if a and b else primary + "_only" if a else "other_only" if b else "neither"
            ].append(k)
    check(
        submitted == list(native["results"])
        and digest(physical) == digest(report["physical"])
        and digest(pairs) == digest(report["paired"])
        and digest(observed) == digest(report["observations"]),
        "paired totals",
    )
    for name, m in totals.items():
        published = report["totals"][name]
        for f in KEYS:
            check(type(published[f]) is int and published[f] == m[f], f)
        origins = {v: m[v + "_passes"] for v in ("written", "selected", "rule")}
        check(
            digest(published["origins"]) == digest(origins)
            and sum(origins.values()) == m["passed"]
            and native["totals"][name]
            == dict(tasks=n, passed=m["upstream"], submitted=m["public"]),
            "upstream or authorship",
        )
        for field, top, bottom in (
            ("written_rate", "written_runs", "written"),
            ("execution_rate", "executions", "edits"),
        ):
            check(published[field] == (round(m[top] / m[bottom], 6) if m[bottom] else None), field)
    return totals, physical


if __name__ == "__main__":
    for scope in (*base.COHORTS, "holdout", "search"):
        totals, actual = recount(scope)
        print(scope, "local usage", dict(actual))
        for name, m in totals.items():
            print(
                scope,
                name,
                f"{m['passed']}/{m['tasks']} held, {m['public']} public, "
                f"{m['executions']}/{m['edits']} edits, {m['corrected_hidden']} corrected, "
                f"{m['upstream']} upstream, {m['tokens']} tokens, {m['model_ms']} ms",
            )
