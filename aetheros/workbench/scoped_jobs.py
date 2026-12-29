"""Opt-in request planner for the R5-02 editor. Approval uses the exact original receipt."""

import asyncio
from aetheros.approvals import ApprovalError
from . import atomic_edit, atomic_jobs, grounded_revision, scoped_prompt


def descriptor():
    return dict(atomic_jobs.reliable_descriptor(), version=scoped_prompt.VERSION)


def validate(job):
    attempts = job.get("attempts") or []
    decision = attempts[-1].get("summary", {}).get("decision", {}) if attempts else {}
    planner = decision.get("request_planner")
    if job.get("scoped"):
        if not (job.get("atomic") and job.get("reliable") and planner == scoped_prompt.VERSION):
            raise ApprovalError("project_candidate_changed", 409)
    elif planner is not None:
        raise ApprovalError("project_candidate_changed", 409)


def generate(job, repo, profile, vectors, effect):
    async def propose():
        async with grounded_revision.local_model(*profile) as ask:

            def sources():
                return atomic_edit.sources(repo, job["sites"])

            client = scoped_prompt.Client(ask, sources)

            async def request(prompt):
                # Record the planner before the editor seals the decision and all request digests.
                decision = job["attempts"][-1]["summary"]["decision"]
                decision["request_planner"] = scoped_prompt.VERSION
                turn = await client(prompt)
                decision["scope_hints"] = list(client.applied)
                return turn

            await atomic_jobs._solve(job, repo, vectors, request, effect)

    job.pop("examples", None)
    asyncio.run(propose())
