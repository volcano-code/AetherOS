"""Opt-in request planner for the R5-02 editor. Approval uses the exact original receipt."""

import asyncio
from aetheros.approvals import ApprovalError
from . import atomic_edit, atomic_jobs, grounded_revision, scoped_prompt


def descriptor():
    return dict(atomic_jobs.reliable_descriptor(), version=scoped_prompt.VERSION)


def validate(job):
    # A restored record may be incomplete. Report the same conflict as the
    # receipt check instead of raising when trying to read a missing summary.
    try:
        decision = job["attempts"][-1]["summary"]["decision"]
        if not isinstance(decision, dict):
            raise TypeError
        if not job.get("scoped"):
            if "request_planner" in decision or "scope_hints" in decision:
                raise ApprovalError("project_candidate_changed", 409)
            return
        edits = decision["counts"]["edits"]
        flags = decision["scope_hints"]
        valid = (
            job["scoped"] is True
            and job.get("atomic") is True
            and job.get("reliable") is True
            and decision.get("request_planner") == scoped_prompt.VERSION
            and type(edits) is int
            and isinstance(flags, list)
            and 0 < len(flags) == edits
            and all(type(flag) is bool for flag in flags)
        )
    except (KeyError, TypeError, IndexError):
        valid = False
    if not valid:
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
