"""Bounded OpenAI agent sessions for public fixtures only. No workspace dispatch."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from aetheros.effects.gateway import content_digest
from aetheros.evaluation.agent_cases import DEMOS
from aetheros.integrations.github import GitHubIssueSnapshot
from aetheros.integrations.hermes.completion import AdmissionError, ProposalBudget
from aetheros.ledger import SQLiteEventStore
from . import openai_agent as agent
from .model_proposal import ProposalContext
from .openai_smoke import OpenAIProvider, _execute_turn, micro_usd
from .orchestrator import TaskOrchestrator
from .proposal_run import proposal_stream_id
from .proposal_store import CandidateStore

OWNER = "openai-demo"
DEFAULT_BUDGET = ProposalBudget(
    wall_seconds=120, max_estimated_micro_usd=agent.MAX_STEPS * micro_usd(10000, 1024),
)


@dataclass(frozen=True, slots=True)
class AgentProvider:
    complete: Callable[[bytes], Awaitable[bytes]] = field(repr=False)
    live: bool
    cancelled: Callable[[], bool] = field(default=lambda: False, repr=False)
    route = agent.ROUTE

    @property
    def endpoint(self):
        return OpenAIProvider.endpoint if self.live else "fixture"


@dataclass(frozen=True, slots=True)
class Session:
    case_id: str
    store: SQLiteEventStore
    owner = OWNER
    harness = agent.HARNESS

    def context(self):
        case = DEMOS[self.case_id]
        timestamp = "2026-12-21T00:00:00Z"
        issue = GitHubIssueSnapshot(
            "fixture/refunds", 42, 99, 7, "https://github.com/fixture/refunds/issues/7",
            "Fix merchant refunds", case.issue, "open", 1, "fixture", timestamp, timestamp, False,
        )
        return ProposalContext(issue, "a" * 40, case.path, case.before, "openai-demo-" + case.slug)

    async def propose(self, runtime, provider: AgentProvider, candidates: CandidateStore,
                      budget=DEFAULT_BUDGET):
        if type(provider) is not AgentProvider or type(provider.live) is not bool:
            raise AdmissionError("route_mismatch")
        context = self.context()
        broker = agent.OpenAIAgentTurn(provider, self, context, budget)
        tasks = TaskOrchestrator(self.store)
        if tasks.get_task(context.task_id):
            raise AdmissionError("existing_attempt")
        tasks.create_task(task_id=context.task_id, user_id=self.owner,
                          goal=context.issue.title, harness=self.harness)
        result = await _execute_turn(
            self.store, context, self.harness, runtime, provider, broker,
            budget, agent.limits(budget), candidates,
        )
        events = self.store.verify_stream(proposal_stream_id(context.task_id))
        if len(events) != 2 or content_digest(events[-1].payload) != content_digest(result.report):
            raise AdmissionError("settlement_mismatch")
        if result.candidate is not None:
            recovered = candidates.recover(
                self.store, context, user_id=self.owner, harness=self.harness,
            )
            if recovered != result.candidate:
                raise AdmissionError("candidate_mismatch")
        return result
