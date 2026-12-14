"""One durable, bounded proposal slot per task. Never replay a reservation."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, field
import hashlib
import time
from uuid import uuid4

from aetheros.effects.gateway import content_digest
from aetheros.harness import HarnessSpec
from aetheros.integrations.hermes.completion import (
    AdmissionError, LIVE_ENDPOINT, OneCompletion, ProposalBudget, Provider,
)
from aetheros.integrations.hermes.local_qwen import LocalQwen, profile
from aetheros.integrations.hermes.proposal_runtime import DockerProposalRuntime, LOCK, bridge_digest
from aetheros.integrations.hermes.source import EXPECTED_HERMES_SHA
from aetheros.ledger import ConcurrentAppendError, EventAppend, GENESIS_HASH, SQLiteEventStore
from aetheros.workspaces.files import WorkspaceEdit
from . import agent_turn
from .github_issue import GitHubIssueService
from .model_proposal import ProposalContext, ProposalRejected
from .models import TaskState
from .orchestrator import TaskOrchestrator
from .proposal_store import CandidateStore, CandidateStoreError
from .repair_policy import child_stream, proposal_heads, verify_host


def proposal_stream_id(task_id: str) -> str:
    return "model-proposal:" + content_digest(task_id)


@dataclass(frozen=True, slots=True)
class ProposalResult:
    report: dict
    candidate: WorkspaceEdit | None = field(default=None, repr=False)


def _reserve(store, context, harness, descriptor, expected_heads, candidate_store, workflow):
    task_stream = TaskOrchestrator.stream_id(context.task_id)
    events = store.verify_stream(task_stream)
    task = TaskOrchestrator._project_task(events)
    if (task is None or task.task_id != context.task_id
            or task.state not in {TaskState.CREATED, TaskState.PLANNED}
            or task.harness_digest != harness.digest):
        raise AdmissionError("task_mismatch")
    issue_stream = GitHubIssueService.stream_id(context.task_id)
    source = store.verify_stream(issue_stream)
    if source and (
        len(source) != 1 or source[0].event_type != "github.issue_bound"
        or source[0].payload.get("task_id") != task.task_id
        or source[0].payload.get("user_id") != task.user_id
        or source[0].payload.get("harness_digest") != harness.digest
        or source[0].payload.get("goal_digest") != content_digest(task.goal)
        or source[0].payload.get("issue_digest") != context.issue.digest
    ):
        raise AdmissionError("issue_mismatch")
    stream = proposal_stream_id(context.task_id)
    issue_head = source[-1].event_hash if source else GENESIS_HASH
    heads = {stream: GENESIS_HASH, task_stream: events[-1].event_hash, issue_stream: issue_head}
    policy = proposal_heads(
        store, context.task_id, descriptor, expected_heads, candidate_store is not None,
        is_repair=context.repair is not None,
    )
    if policy[child_stream(context.task_id)] != GENESIS_HASH:
        policy.update(verify_host(store, context, workflow, candidate_store))
    for guards in (expected_heads, policy):
        for key, head in guards.items():
            if key in heads and heads[key] != head:
                raise ConcurrentAppendError("conflicting proposal guards")
            heads[key] = head
    reservation, = store.append_batch([
        EventAppend(stream, "model.proposal_reserved", "proposal-host", descriptor)
    ], expected_heads=heads)
    return reservation, events[0].event_hash, issue_head


async def propose(
    store: SQLiteEventStore, context: ProposalContext, *, harness: HarnessSpec,
    runtime: DockerProposalRuntime, provider: Provider | LocalQwen, budget: ProposalBudget,
    candidate_store: CandidateStore | None = None, expected_heads: Mapping[str, str] | None = None,
    workflow=None,
) -> ProposalResult:
    """Trusted-host API. Accepting candidate data grants no workspace permission.

    A crash leaves the reservation occupied. An invalid completion consumes the
    same slot as a valid one. Extra guards must hold at reservation. The result
    is still recorded if a parent closes during execution. A managed repair
    requires durable storage before the candidate can be marked accepted.
    """
    if harness.model_route != provider.route:
        raise AdmissionError("route_mismatch")
    goal = context.prompt()
    agent = type(provider) is agent_turn.AgentProvider
    if agent != (provider.route == agent_turn.ROUTE) or agent and workflow is None:
        raise AdmissionError("route_mismatch")
    broker = (agent_turn.AgentTurn(provider, workflow, context, budget, goal, harness.system_prompt)
              if agent else OneCompletion(provider, budget, goal, harness.system_prompt))
    execution_id = str(uuid4())
    descriptor = {
        "version": 1, "execution_id": execution_id, "context_digest": context.digest,
        "harness_digest": harness.digest, "budget": agent_turn.limits(budget) if agent else budget.descriptor(),
        **({"agent_profile": agent_turn.profile()} if agent else {}),
        "route": provider.route,
        "endpoint": provider.endpoint if broker.local else LIVE_ENDPOINT if provider.live else "fixture",
        **({"inference_profile": profile()} if broker.local else {}),
        "model": broker.model, "image_id": runtime.image_id, "hermes_commit": EXPECTED_HERMES_SHA,
        "lock_sha256": LOCK, "bridge_sha256": bridge_digest(),
        "request_sha256": hashlib.sha256(broker.body).hexdigest(), "request_bytes": len(broker.body),
    }
    reservation, task_origin, issue_head = _reserve(
        store, context, harness, descriptor, dict(expected_heads or {}), candidate_store, workflow,
    )
    request = {
        "provider": "custom", "model": broker.model, "goal": goal, "system_prompt": harness.system_prompt,
        "execution_id": execution_id, "user_id": "proposal", "max_iterations": 1,
        "max_tokens": budget.output_tokens,
    }
    evidence = {}
    artifact_digest = None
    started = time.monotonic()
    status, code, candidate = "unknown", "runtime_failure", None
    try:
        remaining = descriptor["budget"]["wall_seconds"]
        if agent and context.repair is not None:
            first = workflow.summary()["rounds"][0]
            remaining -= first["elapsed_ms"] / 1000
            if remaining <= 0:
                raise TimeoutError
        async with asyncio.timeout(remaining):
            await runtime.run(request, broker, evidence)
        if (broker.calls != 1 or broker.content is None or evidence.get("requests") != 1
                or not evidence.get("termination_confirmed") or not evidence.get("cleanup_confirmed")):
            raise AdmissionError("unconfirmed_turn")
        if agent and broker.stop:
            raise ProposalRejected(broker.stop)
        parsed = context.parse(broker.content)
        if candidate_store is not None:
            artifact_digest = candidate_store.save(reservation, task_origin, issue_head, parsed)
        candidate = parsed
        status, code = "accepted", "valid_candidate"
    except CandidateStoreError:
        code = "candidate_store_failure"
    except ProposalRejected as exc:
        status, code = "rejected", exc.code
    except AdmissionError as exc:
        code = str(exc)
    except TimeoutError:
        code = "deadline"
    except asyncio.CancelledError:
        code = "cancelled"
        raise
    except Exception:
        # Never persist diagnostics from transports, the OS or a provider.
        code = "runtime_failure"
    finally:
        report = {
            **descriptor, **broker.metrics(), "runtime": evidence, "status": status, "reason": code,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
            "candidate_digest": content_digest(candidate.to_dict()) if candidate else None,
            "response_sha256": (hashlib.sha256(broker.content.encode()).hexdigest()
                                if broker.content is not None else None),
        }
        if candidate_store is not None:
            report["candidate_artifact_digest"] = artifact_digest
        store.append(
            stream_id=reservation.stream_id, event_type="model.proposal_settled",
            actor_id="proposal-host", payload=report, expected_previous_hash=reservation.event_hash,
        )
    return ProposalResult(report, candidate)
