"""One issue-only Chromium workflow per registered repository snapshot.

Verify the disjoint calibration, proposal receipts and ordered approvals. A
new checkout can additionally reconstruct the MCP reads and original edits.
"""

from types import SimpleNamespace

from aetheros.workbench import (
    delivery_agent as agent,
    delivery_bundle,
    delivery_receipts,
    native_partition as native,
)
from aetheros.workbench.local_repository import Repository
from . import blind_score
from .admission import require
from .admit_runner import fingerprint, hashes
from .fifteen_score import verify_read
from .fourteen_score import same
from .twenty import load


EV = blind_score.EV
PLAN = "158279e3aab8867d2a2b0c22d7dac7854e7961124ad8ef7494bd45702a956197"
STAGES = ("reproduced", "proposed", "tested", "passed", "accepted", "exported", "rehearsed")


def registration():
    plan = load(EV / "native-plan.json")
    _, experiment, reserve = blind_score.registration()
    require(
        fingerprint(plan) == PLAN
        # Preserve the registered prompt version and check every budget against
        # the live policy. Historical receipts never become results for a new prompt.
        and plan["strategy"] == dict(agent.descriptor(), version="R4-23.5")
        and plan["profile"] == experiment["profile"]
        and list(plan["tickets"]) == list(reserve["native"])
        and {k: t["identity"] for k, t in plan["tickets"].items()} == reserve["native"],
        "different native cohort",
    )
    return plan


def aggregate(plan, rows):
    require(list(rows) == list(plan["tickets"]), "cannot omit a workflow")
    for key, row in rows.items():
        states = [row[s] for s in STAGES]
        require(
            row["name"] == plan["tickets"][key]["name"]
            and all(type(s) is bool for s in states)
            and states == sorted(states, reverse=True),
            "skipped step",
        )
    sums = {
        k: sum(r[k] for r in rows.values())
        for k in (*STAGES, "revised", "tokens", "requests", "model_ms")
    }
    repos = {r["name"] for r in rows.values() if r["rehearsed"]}
    return dict(
        **sums,
        tasks=len(rows),
        delivery_repos=len(repos),
        goal_met=(
            len(rows) == plan["target"]
            and sums["rehearsed"] >= plan["minimum"]
            and len(repos) >= plan["minimum_repos"]
        ),
    )


def approvals(jobs, actions):
    expected = []
    for i, job in enumerate(jobs):
        checks = job.get("checks", {})
        rows = [("revise" if i else "deliver", "review" if checks else job["status"])]
        if "public" in checks:
            rows.append(("test", checks["public"]["verdict"]))
        if "independent" in checks:
            rows.append(("accept", checks["independent"]["verdict"]))
        expected.extend([action, status, job["id"], job["binding"]] for action, status in rows)
    require(all(0 <= row["elapsed"] for row in actions), "negative elapsed time")
    same(expected, [[row[k] for k in ("action", "status", "id", "binding")] for row in actions])


def calibration(entry, record):
    desc = record["plan"]
    plan = SimpleNamespace(description=desc, binding=fingerprint(desc))
    bins = delivery_receipts._partition(
        record, lambda row, keep, src: native.verify_receipt(plan, src, keep, row)
    )
    parent = record["parent"]
    require(
        entry["contract"] == fingerprint(record)
        and parent["run"] != record["reference"]["run"]
        and desc["repo"] == entry["repo"]
        and desc["parent_revision"] == entry["parent"]
        and all(entry[k] == desc[k] for k in ("suite", "tests"))
        and entry["dependencies"] == desc["dependency_digest"]
        and entry["image"] == parent["image"]
        and entry["pytest"] == parent["pytest"]
        and all(entry[k] == len(v) for k, v in bins.items())
        and len(set(parent["failed_indices"]).intersection(bins["independent"]))
        == entry["independent_failures"],
        "unexpected native reproduction",
    )


def _attempt(job, profile, strategy):
    (a,) = job["attempts"]
    events, summary = a["events"], a["summary"]
    decision = summary["decision"]
    require(
        a["receipt"] == agent._receipt(a)
        and decision["policy"] == strategy["version"]
        and not summary.get("manual")
        and job["public_examples"] == "[]"
        and job["delivery"] is True
        and job["model"] == profile["arm"]
        and a["tokens"] == sum(e["usage"]["total_tokens"] for e in events)
        and a["elapsed_ms"] == sum(e["elapsed_ms"] for e in events)
        and len(events) == summary["turns"] <= strategy["diagnostics"] + strategy["edits"]
        and all(
            e["model"] == profile["pin"]
            and native.SHA.fullmatch(e["request_sha256"])
            and 0 < e["usage"]["completion_tokens"] <= strategy["output_tokens"]
            and e["usage"]["total_tokens"]
            == e["usage"]["prompt_tokens"] + e["usage"]["completion_tokens"]
            for e in events
        )
        and (not events or events[0]["stage"] == "diagnose")
        and all(e["stage"] in ("edit", "correct") for e in events[1:]),
        "model receipt mismatch",
    )
    if job["status"] == "invalid":
        require(
            not a["diff"]
            and not job.get("checks")
            and job["binding"] == fingerprint([job["id"], a["receipt"]]),
            "invalid proposal",
        )
    else:
        require(
            decision["origin"] == "model"
            and decision["patch"] == fingerprint(a["diff"])
            and a["edits"]
            and a["proofs"]
            and len(events) >= 2,
            "unattributed proposal",
        )
    return a


def _link(jobs):
    first = jobs[0]
    require(
        first["round"] == 1 and not first.get("parent") and not first.get("native_feedback"),
        "prior evidence in first issue",
    )
    if len(jobs) == 2:
        second = jobs[1]
        public = first["checks"]["public"]
        require(
            first["status"] == "superseded"
            and first["successor"] == second["id"]
            and second["parent"] == first["id"]
            and second["parent_binding"] == first["binding"]
            and second["round"] == 2
            and first["binding"] != second["binding"]
            and public["verdict"] == "failed"
            and public["seal"] == second["native_feedback"]["receipt"],
            "unlinked correction",
        )


def _replay(repo, job, a, changed, seen):
    if a["proofs"]:
        site = job["citation"]
        verify_read(site, repo.excerpt(site), a["proofs"], seen)
    if job["status"] != "invalid":
        same(changed, hashes(agent.candidate(repo, job)))


def workflow(plan, entry, folder, root=None, seen=None):
    record = load(folder / "contract.json")
    calibration(entry, record)
    walk = load(folder / "walk.json")
    jobs = walk["jobs"]
    require(
        1 <= len(jobs) <= 1 + plan["max_revisions"] and not walk["errors"], "incomplete session"
    )
    _link(jobs)
    approvals(jobs, walk["actions"])
    repo = Repository.open(str(root) + "::" + entry["parent"]) if root is not None else None
    attempts = []
    for job in jobs:
        require(
            all(job[k] == entry[k] for k in ("repo", "contract", "issue"))
            and job["revision"] == entry["parent"],
            "wrong workflow",
        )
        a = _attempt(job, plan["profile"], plan["strategy"])
        attempts.append(a)
        changed = walk["changed"].get(job["id"])
        if repo:
            _replay(repo, job, a, changed, seen)
        if job.get("checks"):
            status = "failed" if job["status"] == "superseded" else job["status"]
            delivery_receipts.check_stages(
                record,
                dict(job, status=status),
                changed,
                job["checks"]["public"]["after"]["source"],
            )
    final = jobs[-1]
    passed = any(j.get("checks", {}).get("public", {}).get("verdict") == "passed" for j in jobs)
    accepted = final["status"] == "verified"
    require(
        final["status"] in ("invalid", "failed", "independent_failed", "verified"),
        "unconfirmed workflow",
    )
    digest = walk["digest"]
    replay = folder / "replay.json"
    package = folder / "bundle.json"
    require(
        bool(digest) == package.exists()
        and (not digest or accepted)
        and (not replay.exists() or digest),
        "unexpected export",
    )
    if digest:
        doc = load(package)
        data = delivery_bundle.check_digest(doc, digest)
        same(data["contract"], record)
        same(data["job"], {k: final[k] for k in delivery_bundle.RECEIPT_FIELDS})
        require(
            data["patch"] == attempts[-1]["diff"]
            and data["proposal"]["receipt"] == attempts[-1]["receipt"],
            "different export",
        )
        if replay.exists():
            delivery_receipts.audit(doc, load(replay), digest)
    return dict(
        name=entry["name"],
        status=final["status"],
        reproduced=True,
        proposed=any(a["diff"] for a in attempts),
        tested=any(j.get("checks") for j in jobs),
        passed=passed,
        accepted=accepted,
        exported=bool(digest),
        rehearsed=replay.exists(),
        revised=len(jobs) == 2,
        symbol=final["citation"]["symbol"],
        error=attempts[-1]["error"],
        requests=sum(len(a["events"]) for a in attempts),
        tokens=sum(a["tokens"] for a in attempts),
        model_ms=sum(a["elapsed_ms"] for a in attempts),
        elapsed_s=round(sum(a["elapsed"] for a in walk["actions"]), 3),
        public=entry["public"],
        independent=entry["independent"],
        independent_failures=entry["independent_failures"],
        digest=digest,
        walk=fingerprint(walk),
    )


def recount(roots=None):
    plan = registration()
    seen = set()
    rows = {
        k: workflow(plan, t, EV / "native" / k, roots[t["name"]] if roots else None, seen)
        for k, t in plan["tickets"].items()
    }
    return dict(plan=PLAN, scope="native", rows=rows, metrics=aggregate(plan, rows))
