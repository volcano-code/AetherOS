"""Count complete package fixes from ordinary CLI receipts. No project or model required."""

from collections import Counter
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SPEC = spec_from_file_location("base_count", ROOT.parent / "recount.py")
base = module_from_spec(SPEC)
SPEC.loader.exec_module(base)
read, check, digest = base.read, base.check, base.digest
MODES = ("rules", "adaptive")


def check_package(package, expected, ctrl, seen):
    runs = package["runs"]
    count = len(ctrl["rows"])
    failed = [i for i in range(count) if digest(ctrl["before"][i]) != digest(ctrl["after"][i])]
    check(
        list(runs) == ["parent", "reference", *expected]
        and runs["parent"]["failed_indices"] == failed
        and not runs["reference"]["failed_indices"],
        "uncalibrated package",
    )
    for role, row in runs.items():
        check(
            row["status"] == "completed"
            and row["run"] not in seen
            and row["cleaned"]
            and row["exited"]
            and row["source"] == package["sources"][role]
            and row["collected"] == row["total"] == len(row["nodes"]) == count
            and row["selected"] == list(range(count))
            and row["skipped"] == 0
            and row["collection"] == runs["parent"]["collection"]
            and row["environment"] == runs["parent"]["environment"]
            and row["failed"] == len(row["failed_indices"]),
            "incomplete run",
        )
        seen.add(row["run"])


def count_slot(slot, task, expects, mode, seen, policy):
    n = Counter(tasks=1)
    if "error" in slot:
        n.update(interrupted=1)
        return n
    ev = slot["evidence"]
    check(digest(ev) == slot["summary"]["digest"] and ev["binding"]["mode"] == mode, "slot")
    point = ev["location"]
    choice = point["choice"]
    hit = point["probes"][choice] if choice is not None else None
    if hit:
        site = hit["sites"]["A"]
        n["located"] = int(
            site["path"] == task["path"]
            and site["revision"] == task["parent"]
            and site["symbol"].split(".")[-1] == task["symbol"]
            and site["start"] == task["lines"][0]
        )
    rows = ev["attempts"]
    n["attempted"] = int(bool(rows))
    n["executed"] = int(any(r["executed"] for r in rows))
    for row in rows:
        if row["turn"] is not None:
            check(mode == "adaptive", "unexpected inference")
            tokens, _, ms = base.check_turn(row["turn"], policy, seen)
            n.update(requests=1, tokens=tokens, elapsed_ms=ms)
        n["written_executed"] += int(row["executed"] and row["origin"] == "written")
    check(n["requests"] <= 4, "model budget")
    passes = [i for i, r in enumerate(rows) if r["status"] == "public_pass"]
    if slot["patch"]:
        last = rows[-1]
        check(
            passes == [len(rows) - 1]
            and last["executed"]
            and digest([r["value"] for r in last["observed"]]) == digest(expects)
            and digest(slot["patch"]) == last["patch"]
            and sha256(slot["patch"].encode()).hexdigest() == ev["patch"],
            "changed patch",
        )
        n.update(submitted=1)
    else:
        check(not passes and not ev["patch"], "lost submission")
    return n


def recount(folder=ROOT):
    plan, public, policy, batch, answer, raw, report = (
        read(folder / (k + ".json"))
        for k in ("plan", "public", "policy", "frozen", "controls", "receipts", "report")
    )
    model = read(folder.parent / "policy.json")
    check(
        plan["tasks"] == list(batch["records"]) == list(answer["tasks"]) == list(public["tasks"])
        and digest(plan) == batch["registration"]
        and digest(public) == plan["public"]
        and digest(policy) == plan["policy"]
        and digest(answer) == public["commitment"] == report["controls"]
        and digest(batch["records"]) == batch["seal"] == report["seal"]
        and digest(raw) == report["receipts"],
        "registration",
    )
    total = {m: Counter() for m in MODES}
    seen = set()
    for k, entry in batch["records"].items():
        path = folder / "tickets" / (k + ".json")
        check(sha256(path.read_bytes()).hexdigest() == public["tasks"][k]["sha256"], "ticket order")
        examples = read(path)["examples"]
        task, ctrl = answer["tasks"][k], answer["controls"][k]
        ticket = dict(
            inputs=[e["args"] for e in examples],
            expected=[["value", e["expected"]] for e in examples],
            actual=[["value", e["actual"]] for e in examples],
        )
        base.partition(ticket, ctrl)
        check(json.dumps(ticket["inputs"]) == json.dumps(ctrl["rows"][:4]), "keyword order")
        check(list(entry["arms"]) == plan["order"][k], "order")
        counts = {
            m: count_slot(entry["arms"][m], task, ticket["expected"], m, seen, model) for m in MODES
        }
        expected = [m for m, n in counts.items() if n["submitted"] and n["located"]]
        package = raw["packages"][k]
        check_package(answer["admission"][k], [], ctrl, seen)
        check_package(package, expected, ctrl, seen)
        for m, n in counts.items():
            if m in expected and not package["runs"][m]["failed_indices"]:
                rows = entry["arms"][m]["evidence"]["attempts"]
                n.update(
                    passed=1,
                    recovered=int(
                        any(r["executed"] and r["status"] == "failed" for r in rows[:-1])
                    ),
                    via_refinement=int(rows[-1]["stage"] == "refine"),
                )
                n[rows[-1]["origin"]] += 1
            if n["submitted"]:
                n["upstream"] = int(base.upstream(raw["upstream"][k]["groups"], m))
            check(
                bool(n["passed"]) == (report["tasks"][k]["arms"][m]["status"] == "passed"),
                "per ticket",
            )
            total[m].update(n)
    for m, n in total.items():
        stats = report["totals"][m]
        for field in (
            "tasks",
            "located",
            "submitted",
            "attempted",
            "executed",
            "passed",
            "recovered",
            "written",
            "rule",
            "via_refinement",
            "interrupted",
        ):
            check(n[field] == stats[field], m + " " + field)
        for field in ("requests", "written_executed", "tokens", "elapsed_ms"):
            check(n[field] == stats["measured"][field], m + " " + field)
        check(n["upstream"] == report["upstream"]["totals"][m]["passed"], "upstream")
    return total


if __name__ == "__main__":
    print(json.dumps(recount(), indent=2))
