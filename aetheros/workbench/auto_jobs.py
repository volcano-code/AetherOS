"""Issue-only jobs. Keep public examples and generated source out of the project list."""

import asyncio
import json
import os
import re
from dataclasses import replace

from aetheros.approvals import ApprovalError
from aetheros.integrations.hermes.workspace_client import parse_protocol_json

from . import autopilot, guided, local_deployment, local_execution as engine
from .local_repository import fingerprint


def configured():
    profiles = {m.arm: (m, None) for m in autopilot.models.BASELINES}
    tag = os.getenv("AETHEROS_CODER_TAG")
    pin = os.getenv("AETHEROS_CODER_MANIFEST_SHA256")
    if tag or pin:
        if not tag or not pin:
            raise ValueError("configure both local Coder tag and manifest hash")
        profiles["coder"] = (
            autopilot.models.Profile("coder", tag, pin),
            os.getenv("AETHEROS_CODER_ROOT"),
        )
    path = os.getenv("AETHEROS_LOCAL_DEPLOYMENT")
    if path:
        deployed, root = local_deployment.load(path)
        profiles[deployed.arm] = (deployed, root)
    return profiles


def choices(profiles, manual):
    available = [dict(m) for m in manual]
    for entry in available:
        if entry["id"] in profiles and profiles[entry["id"]][1]:
            entry["ready"] = True
    if "coder" in profiles:
        profile, root = profiles["coder"]
        try:
            autopilot.models.transport(profile, root)._mounts("coder")
            ready = True
        except (OSError, KeyError, ValueError):
            ready = False
        available.append(dict(id="coder", name=profile.name, manifest=profile.pin, ready=ready))
    return available


def issue_text(raw):
    issue = raw.strip() if type(raw) is str else ""
    if (not issue or re.search(r"[\x00-\x09\x0b-\x1f\x7f\ud800-\udfff]", issue)
            or len(issue.encode()) > 1200):
        raise ValueError("invalid_project_issue")
    return issue


def ticket(issue, raw):
    try:
        rows = parse_protocol_json(raw.encode())
        exceptions = {}
        if isinstance(rows, list):
            for idx, row in enumerate(rows):
                if isinstance(row, dict) and "actual_error" in row:
                    name = row.pop("actual_error")
                    if (
                        "actual" in row
                        or not isinstance(name, str)
                        or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,63}", name)
                    ):
                        raise ValueError("invalid exception")
                    exceptions[idx] = name
                    row["actual"] = None
        value = autopilot.from_json(issue, rows)
        json.dumps(rows, ensure_ascii=False).encode()
        return replace(
            value,
            actual=[
                ["error", exceptions[i]] if i in exceptions else v
                for i, v in enumerate(value.actual)
            ],
        )
    except (ValueError, OverflowError, RecursionError):
        raise ApprovalError("invalid_examples", 400) from None


def generate(job, repo, profile):
    value = ticket(job["issue"], job.pop("examples"))
    location, audit, code = asyncio.run(guided.generate(repo, value, *profile))
    audit = audit or dict(status="not_located", attempts=[], turns=[], rejected=[])
    turns = audit["turns"]
    attempts = audit["attempts"]
    receipt = fingerprint([location, audit])
    if "cite" in audit:
        job["citation"] = audit["cite"]
    start = job["citation"].get("start", 1)
    summary = dict(
        probes=len(location["probes"]),
        tool=audit.get("tool", {}).get("tool"),
        lines=[start + r["at"] - 1 for r in audit.get("rank", [])[:3]],
        turns=len(turns),
        errors=[r["error"] for r in audit["rejected"]][:6],
        trials=[
            dict(line=start + r["at"] - 1, origin=r["origin"], failures=len(r["failed"]))
            for r in attempts
        ],
        status=audit["status"],
    )
    attempt = dict(
        error=None if code else audit["status"],
        summary=summary,
        receipt=receipt,
        calls=sum(len(p) for p in audit.get("proofs", [])),
        tokens=sum(t["usage"]["total_tokens"] for t in turns),
        elapsed_ms=sum(t["elapsed_ms"] for t in turns),
    )
    job["attempts"].append(attempt)
    if code is None:
        job.update(status="invalid", binding=fingerprint([job["id"], receipt]))
        return
    module, diff = autopilot.candidate_module(repo, job["citation"], code)
    attempt.update(code=code, diff=diff)
    job.update(binding=engine.binding(repo, job, module, diff), status="review")
