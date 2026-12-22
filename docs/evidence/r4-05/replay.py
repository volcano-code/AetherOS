"""Standalone counter replay for the R4-05 release. No repository, Git, model or Docker."""

from hashlib import sha256
import json
from pathlib import Path

INDEX = "91f2bce36b66b3098a056ce90756a3d07c49b71c851fd3943c7019962b7c14c2"


def require(value):
    if not value:
        raise ValueError("R4-05 evidence mismatch")


def check(root):
    index = (root / "SHA256SUMS").read_bytes()
    require(sha256(index).hexdigest() == INDEX)
    data = {}
    for line in index.decode().splitlines():
        expected, name = line.split("  ")
        raw = (root / name).read_bytes()
        require(sha256(raw).hexdigest() == expected)
        data[name] = json.loads(raw)
    slots = [s["id"] for s in data["protocol.json"]["schedule"]]
    require(slots == "H1-A H1-B H2-B H2-A D1-B D1-A D2-A D2-B C1-A C1-B".split())
    require(data["preflight.json"]["ready"]["formal_runs"] == 0)
    sessions, runs = set(), set()

    def usage(turn):
        m, r = turn["metrics"], turn["runtime"]
        require(m["live_attempts"] == 0 and m["usage_source"] == "ollama"
                and r["requests"] == 1 and r["session_sha256"] not in sessions)
        sessions.add(r["session_sha256"])
        counts = m["usage"]
        require(counts["total_tokens"] == counts["prompt_tokens"] + counts["completion_tokens"])
        return counts["total_tokens"]

    def pair(batch, report, expected):
        rows = []
        for slot, grade, row in zip(batch["results"], report["grades"], report["rows"], strict=True):
            trace, prop = slot["trace"], slot["proposal"]
            require(slot["slot"]["id"] == row["id"] and row["case"] == "P0")
            require(row["status"] == expected and row["located"] is True)
            loc = trace["location"]
            turns = [loc] if row["arm"] == "A" else [s["turn"] for s in loc["steps"]]
            turns.append(trace["editor"])
            total = sum(usage(t) for t in turns)
            require(total == row["tokens"] == prop["usage"]["total_tokens"]
                    and len(turns) == row["calls"] == prop["calls"]
                    and trace["elapsed_ms"] == prop["elapsed_ms"] == row["elapsed_ms"])
            edit = json.loads(trace["editor"]["response"])
            if expected == "invalid":
                require(grade is None and edit["before"] == edit["after"] and not row["applied"])
            else:
                receipt = grade["receipt"]
                require(grade["approval"]["by"] == "scripted-evaluation"
                        and receipt["patch_sha256"] == prop["patch_sha256"]
                        and receipt["status"] == expected and edit["replacement"] != edit["before"])
                for a, b, n in zip(receipt["after"], receipt["clean"], (20, 12), strict=True):
                    require(a["matched"] == a["total"] == b["matched"] == b["total"] == n
                            and a["observed_sha256"] == b["observed_sha256"])
                    for test in (a, b):
                        require(test["run_id"] not in runs)
                        runs.add(test["run_id"])
            rows.append(row)
        require([r["id"] for r in rows] == ["P0-A", "P0-B"])
        return rows

    initial = pair(data["pilot/initial.json"], data["pilot/initial-report.json"], "invalid")
    probe = usage(data["pilot/probe.json"])
    final = pair(data["pilot/frozen.json"], data["pilot/report.json"], "passed")
    total = sum(r["tokens"] for r in initial + final) + probe
    return dict(registered_slots=slots, formal_runs=0, formal_score=None,
                initial=initial, probe_tokens=probe, final=final,
                local_calls=len(sessions), tokens=total, paid_calls=0, isolated_runs=len(runs))


if __name__ == "__main__":
    print(json.dumps(check(Path(__file__).resolve().parent), indent=2))
