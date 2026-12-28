"""Approval boundary for a proposal covering at most two committed functions."""

import asyncio
from dataclasses import replace
import re

from aetheros.approvals import ApprovalError
from aetheros.history.snapshot import digest

from . import (
    auto_jobs,
    coedit,
    compact_agent,
    compact_edit,
    expression_agent,
    expression_edit,
    grounded_revision,
    guided_agent,
    linked_agent,
    live_resolution,
    long_agent,
    long_edit,
    recovery_agent,
    resolution,
    rule_search,
    statement_edit,
)
from . import local_execution as engine
from .local_repository import fingerprint


PREFERRED_POLICY = "guided"


def expression_policy(job):
    if job.get("rules_only"):
        if (job.get("model") not in rule_search.ROUTES
                or any(job.get(k) for k in ("compact", "recover", "delivery"))
                or not all(job.get(k) for k in ("linked", "guided", "expression", "resolve", "auto"))):
            raise ApprovalError("project_candidate_changed", 409)
        return rule_search
    if job.get("recover"):
        if not all(
            job.get(k) for k in ("linked", "guided", "expression", "resolve", "auto")
        ) or job.get("compact"):
            raise ApprovalError("project_candidate_changed", 409)
        return recovery_agent
    if job.get("resolve") and not job.get("guided"):
        raise ApprovalError("project_candidate_changed", 409)
    if job.get("guided"):
        if job.get("compact") or not job.get("expression"):
            raise ApprovalError("project_candidate_changed", 409)
        return resolution if job.get("resolve") else guided_agent
    return compact_agent if job.get("compact") else expression_agent


def edit_steps(audit):
    """Release the ordered edit outcomes without exporting examples, raw answers or tool data."""
    corrections = [r for r in audit["rejected"] if "strategy" in r]
    focus = audit.get("focus", [])
    steps = []
    for event in audit["events"]:
        if event["origin"] != "model" or not event["round"]:
            continue
        i = event["round"] - 1
        rejected = corrections[i] if i < len(corrections) else {}
        detail = focus[i] if i < len(focus) else rejected
        if not rejected:
            chosen = audit["attempts"][audit["selected"]]
            anchors = [e["at"] for e in chosen["edits"]]
        else:
            anchors = detail.get("anchors", [])
        steps.append(
            dict(
                round=event["round"],
                anchors=[k for k in anchors if re.fullmatch(r"[AB][1-9][0-9]{0,5}", k)],
                normalized=detail.get("normalized", False),
                executed=event["executed"],
                error=event["error"],
                failed=event.get("failed", 0),
                regressed=event.get("regressed", 0),
                repeated=rejected.get("repeated", False),
            )
        )
    return steps


def binding(repo, job, modules, patch):
    base = fingerprint(
        dict(
            sites=job["sites"],
            files={path: engine.binding(repo, job, data, patch) for path, data in modules.items()},
        )
    )

    if job.get("expression"):
        last = job["attempts"][-1]
        if job.get("resolve"):
            base = fingerprint([base, job["native_binding"], job["test_problem"]])
        if job.get("rules_only"):
            base = fingerprint([base, job["model"], job["public_examples"], job.get("contract")])
        if job.get("recover"):
            base = fingerprint(
                [
                    base,
                    job["public_examples"],
                    job.get("parent"),
                    job.get("parent_binding"),
                    job.get("native_feedback"),
                ]
            )
        if job.get("policy") != expression_policy(job).VERSION:
            raise ApprovalError("project_candidate_changed", 409)
        return fingerprint(
            [
                job["policy"],
                base,
                last["receipt"],
                last["summary"],
                last.get("events"),
                last.get("edits"),
                last["code"],
            ]
        )
    if job.get("statement"):
        last = job["attempts"][-1]
        if job.get("policy") != grounded_revision.VERSION:
            raise ApprovalError("project_candidate_changed", 409)
        return fingerprint(
            [
                job["policy"],
                base,
                last["receipt"],
                last["summary"].get("decision"),
                last.get("events"),
            ]
        )
    return fingerprint(["long-v1", base]) if job.get("extended") else base


def renderer(job):
    if job.get("statement"):
        return statement_edit
    return long_edit if job.get("extended") else coedit


def rebuild(repo, job):
    """Re-parse the approval snapshot. A missing expression plan is never a rule patch."""
    last = job["attempts"][-1]
    if (job.get("guided") or job.get("compact")) and not job.get("expression"):
        raise ApprovalError("project_candidate_changed", 409)
    if not job.get("expression"):
        return renderer(job).render(repo, job["sites"], last["code"])
    decision = last["summary"]["decision"]
    if (
        decision["policy"] != expression_policy(job).VERSION
        or job.get("policy") != decision["policy"]
    ):
        raise ApprovalError("project_candidate_changed", 409)
    if job.get("rules_only") and decision["origin"] != "grammar":
        raise ApprovalError("project_candidate_changed", 409)
    if decision["origin"] == "grammar" and "edits" not in last:
        modules, diff = statement_edit.render(repo, job["sites"], last["code"])
    elif decision["origin"] == "model" and last.get("edits"):
        editor = compact_edit if job.get("compact") or job.get("guided") else expression_edit
        changes, modules, diff = editor.apply(repo, job["sites"], last["edits"])
        if changes != last["code"]:
            raise ApprovalError("project_candidate_changed", 409)
    else:
        raise ApprovalError("project_candidate_changed", 409)
    if fingerprint(diff) != decision["patch"]:
        raise ApprovalError("project_candidate_changed", 409)
    return modules, diff


def generate(job, repo, profile, *, vectors=None, effect=None):
    ticket = auto_jobs.ticket(job["issue"], job.pop("examples"))
    agent = long_agent if job.get("extended") else linked_agent
    if job.get("statement") or job.get("expression"):
        agent = expression_policy(job) if job.get("expression") else grounded_revision
        job["policy"] = agent.VERSION
    options = dict(vectors=vectors) if job.get("resolve") else {}
    if job.get("rules_only"):
        options.update(route=job["model"], effect=effect)
    if job.get("recover"):
        options.update(native=job.get("native_feedback"), effect=effect)
    if agent is resolution and effect is not None:
        agent = live_resolution
        options.update(effect=effect)
    location, audit, changes = asyncio.run(agent.generate(repo, ticket, *profile, **options))
    audit = audit or dict(
        status="ambiguous" if location["ambiguous"] else "not_located",
        attempts=[],
        turns=[],
        rejected=[],
    )
    turns = audit["turns"]
    receipt = fingerprint([location, audit])
    if "sites" in audit:
        job.update(citation=audit["sites"]["A"], sites=audit["sites"])
    frames = []
    if location.get("choice") is not None:
        hit = location["probes"][location["choice"]]
        for observation in hit.get("observations", []):
            if observation.get("frames"):
                frames.append(
                    dict(
                        error=observation["value"][1],
                        types=sorted(
                            {kind for _, row in observation["frames"] for kind in row.values()}
                        ),
                        depth=len(observation["frames"]),
                    )
                )
    start = job["citation"].get("start", 1)
    summary = dict(
        probes=len(location["probes"]),
        tool=audit.get("tool"),
        lines=[start + s["at"] - 1 for s in audit.get("rank", [])[:3]],
        turns=len(turns),
        errors=[r["error"] for r in audit["rejected"]][:6],
        trials=[
            dict(functions=r["functions"], origin=r["origin"], failures=len(r["failed"]))
            for r in audit["attempts"]
        ],
        status=audit["status"],
        semantic=len(location["search"].get("order", [])),
        exceptions=frames[:2],
    )
    if job.get("statement") or job.get("expression"):
        if job.get("resolve"):
            summary["resolution"] = resolution.summary(location)
            summary["semantic"] = summary["resolution"]["functions"]
        if "decision" in audit:
            summary["decision"] = audit["decision"]
        if job.get("expression"):
            summary["steps"] = edit_steps(audit)
        if job.get("recover") and audit.get("correction"):
            summary["correction"] = audit["correction"]
        summary["alias_grounded"] = audit.get("alias_grounded", False)
        summary["revisions"] = [
            dict(
                strategy=r["strategy"],
                error=r["error"],
                repeated=r["repeated"],
                failed=len(r.get("failed_rows", [])),
                regressed=len(r.get("regressed", [])),
            )
            for r in audit["rejected"]
            if "strategy" in r
        ]
    attempt = dict(
        error=None if changes else audit["status"],
        summary=summary,
        receipt=receipt,
        calls=sum(len(proof) for group in audit.get("proofs", {}).values() for proof in group),
        tokens=sum(t["usage"]["total_tokens"] for t in turns),
        elapsed_ms=sum(t["elapsed_ms"] for t in turns),
    )
    if "events" in audit:
        attempt["events"] = audit["events"]
    job["attempts"].append(attempt)
    if not changes:
        job.update(status="invalid", binding=fingerprint([job["id"], receipt]))
        return
    attempt["code"] = changes
    if job.get("expression") and audit["decision"]["origin"] == "model":
        attempt["edits"] = audit["attempts"][audit["selected"]]["edits"]
        summary["anchors"] = [
            dict(
                at=e["at"],
                role=e["proof"]["role"],
                scope=e["proof"]["scope"],
                kind=e["proof"]["kind"],
                position=e["proof"]["position"],
            )
            for e in attempt["edits"]
        ]
    modules, diff = rebuild(repo, job)
    attempt["diff"] = diff
    job.update(binding=binding(repo, job, modules, diff), status="review")


def candidate(repo, job):
    last = job["attempts"][-1]
    try:
        modules, diff = rebuild(repo, job)
    except (KeyError, ValueError, TypeError, SyntaxError, OverflowError, RecursionError):
        raise ApprovalError("project_candidate_changed", 409) from None
    if last["diff"] != diff or binding(repo, job, modules, diff) != job["binding"]:
        raise ApprovalError("project_candidate_changed", 409)
    return modules


def test_snapshot(repo, path, modules):
    snapshot = replace(repo, files={**repo.files, **modules})
    result = engine.run_tests(snapshot, path, snapshot.files[path])
    return dict(result, modules={p: digest(data) for p, data in modules.items()})
