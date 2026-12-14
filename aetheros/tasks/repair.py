"""One Issue, one Git parent, at most two independently approved edits.

The parent joins existing source, proposal, test and delivery transactions.
No caller-supplied test result, oracle feedback or automatic consent enters
the workflow. This first profile uses the offline development catalogue.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import uuid4

from aetheros.effects.gateway import content_digest
from aetheros.evaluation import check_development
from aetheros.evaluation.agent_cases import PUBLIC, DEMOS, readonly, sources
from . import agent_turn
from aetheros.harness import HarnessSpec
from aetheros.integrations.github import GitHubBase
from aetheros.integrations.hermes.completion import AdmissionError, ProposalBudget, Provider
from aetheros.integrations.hermes.local_qwen import LocalQwen, q
from aetheros.ledger import EventAppend, GENESIS_HASH
from aetheros.testing.backend import TestBackendResult
from aetheros.testing.snapshot import SnapshotFile, _revision
from .github_issue import GitHubIssueService, _identifier
from .model_proposal import ProposalContext, RepairFeedback
from .models import TaskState
from .orchestrator import TaskExecutionError, TaskExecutionUnknown
from .proposal_run import proposal_stream_id, propose
from .proposal_store import CandidateStore
from .repair_policy import child_stream
from .test_execution import TestExecutionService
from .workspace import WorkspaceTaskService
from .workspace_recovery import WorkspaceReviewRecovery


@dataclass(frozen=True, slots=True)
class RepairWorkflow:
    issues: GitHubIssueService
    candidates: CandidateStore
    base: GitHubBase
    harness: HarnessSpec
    owner: str
    request_id: str
    issue_number: int
    case_id: str
    image_id: str
    max_requests: int = 2
    budget: ProposalBudget = ProposalBudget()

    def __post_init__(self):
        _identifier(self.owner)
        _identifier(self.request_id)
        if (type(self.max_requests) is not int or self.max_requests not in (1, 2)
                or type(self.budget) is not ProposalBudget
                or self.harness.model_route not in ("offline-fixture-v1", q.ROUTE, agent_turn.ROUTE)):
            raise ValueError("only one or two offline proposal slots are admitted")
        case = PUBLIC[self.case_id]
        if self.case_id in DEMOS and self.harness.model_route != agent_turn.ROUTE:
            raise TaskExecutionError("demo requires the agent profile")
        if {item.path: item.content for item in self.base.files} != sources(case):
            raise TaskExecutionError("base does not match the selected development profile")

    @property
    def store(self):
        return self.issues.tasks.store

    @property
    def stream(self):
        return "repair:" + content_digest([self.owner, self.request_id])

    def _policy(self):
        per_round = (agent_turn.limits(self.budget) if self.harness.model_route == agent_turn.ROUTE
                     else self.budget.descriptor())
        totals = {k: v * self.max_requests for k, v in per_round.items() if k != "version"}
        if self.harness.model_route == agent_turn.ROUTE:
            totals["wall_seconds"] = per_round["wall_seconds"]
        # Reserve the full slot ceiling even if usage is unavailable. Unused
        # capacity never authorizes a third request or a larger second turn.
        return {
            "version": 1, "parent": self.stream, "owner_digest": content_digest(self.owner),
            "candidate_root": content_digest(str(self.candidates.root)),
            "issue_number": self.issue_number, "issue_client": self.issues.client.digest,
            "base_digest": content_digest(self.base.to_dict()), "base_commit": self.base.commit_sha,
            "harness_digest": self.harness.digest, "route": self.harness.model_route,
            "case_id": self.case_id, "path": PUBLIC[self.case_id].path,
            "profile_digest": content_digest(PUBLIC[self.case_id].manifest()),
            "image_id": self.image_id, "budget": per_round,
            "limits": totals,
        }

    def _history(self):
        events = self.store.verify_stream(self.stream)
        if events:
            policy = self._policy()
            if any(events[0].payload.get(key) != value for key, value in policy.items()):
                raise TaskExecutionError("request identity was already bound to another configuration")
        return events

    def _prior(self, events):
        """Re-open the exact first candidate and bind the source evidence heads."""
        first, testing, closed = events[:3]
        if (first.event_type != "repair.opened" or first.payload["round"] != 1
                or testing.event_type != "repair.testing" or closed.event_type != "repair.closed"
                or closed.payload["outcome"] != "repairable" or self.max_requests != 2):
            raise TaskExecutionError("only an attested first development failure permits repair")
        guards = dict(closed.payload["heads"])
        for stream, expected in guards.items():
            records = self.store.verify_stream(stream)
            if not records or records[-1].event_hash != expected:
                raise TaskExecutionError("first-round evidence changed")
        before = self._context_for(first.payload, None)
        candidate = self._recover(before)
        return RepairFeedback(
            candidate.replacement, closed.payload["evidence_digest"], closed.payload["feedback_codes"],
        ), guards

    def _context_for(self, data, feedback):
        binding = self.issues.read(data["task_id"])
        context = ProposalContext.from_base(
            binding.issue, self.base, data["path"], task_id=binding.task_id, repair=feedback,
        )
        if (context.digest != data["context_digest"] or binding.user_id != self.owner
                or binding.harness_digest != self.harness.digest):
            raise TaskExecutionError("repair source binding changed")
        return context

    def _recover(self, context):
        return self.candidates.recover(self.store, context, user_id=self.owner, harness=self.harness)

    def _active(self):
        events = self._history()
        if not events or events[-1].event_type != "repair.opened":
            raise TaskExecutionError("repair is not awaiting a candidate or edit")
        current = events[-1]
        feedback, guards = (None, {}) if len(events) == 1 else self._prior(events)
        context = self._context_for(current.payload, feedback)
        return context, current, {self.stream: current.event_hash, **guards}

    def context(self) -> ProposalContext:
        return self._active()[0]

    def begin(self, tests: TestExecutionService, *, repair=False) -> str:
        """Open a child atomically. Replaying a start returns its original ID."""
        history = self._history()
        workspace = tests.workspace
        if (tests.tasks.store.database != self.store.database
                or workspace.allowed_paths != (PUBLIC[self.case_id].path,)
                or workspace.read_only_paths != readonly(PUBLIC[self.case_id])
                or self.candidates.root.is_relative_to(workspace.root)
                or self.issues.artifacts.root.is_relative_to(workspace.root)):
            raise TaskExecutionError("incorrect ledger or workspace scope")
        if type(repair) is not bool:
            raise ValueError("repair must be a boolean")
        number = 2 if repair else 1
        for event in history:
            if event.event_type == "repair.opened" and event.payload["round"] == number:
                if (event.payload["workspace_digest"] != workspace.digest
                        or event.payload["backend_digest"] != tests.backend.digest):
                    raise TaskExecutionError("request already bound to a different workspace")
                return event.payload["task_id"]
        guards = {}
        feedback = None
        if repair:
            if len(history) != 3:
                raise TaskExecutionError("no first round eligible for repair")
            feedback, guards = self._prior(history)
            tests.evidence.load(history[2].payload["run_id"], expected_digest=feedback.evidence_digest)
            snapshot = tests.snapshots.load(history[2].payload["run_id"])
            if snapshot.digest != history[1].payload["snapshot_digest"]:
                raise TaskExecutionError("first snapshot changed after development testing")
            first = history[0].payload
            self.issues.verify_current(self.issues.read(first["task_id"]))
            if (first["root_digest"] == content_digest(str(workspace.root))
                    or first["backend_digest"] != tests.backend.digest):
                raise TaskExecutionError("repair requires a separate workspace and the same backend")
        expected = _revision(tuple(
            SnapshotFile(f.path, len(f.content.encode()), f.sha256) for f in self.base.files
        ))
        if tests.snapshots.revision_for(workspace) != expected:
            raise TaskExecutionError("repair requires the exact clean parent and test driver")
        task_id = str(uuid4())
        issue, creation, heads = self.issues._stage_task(
            self.issue_number, user_id=self.owner, goal="Fix the reviewed Issue",
            harness=self.harness, task_id=task_id,
        )
        if repair and issue.digest != history[0].payload["issue_digest"]:
            raise TaskExecutionError("Issue changed during repair intake")
        context = ProposalContext.from_base(
            issue, self.base, PUBLIC[self.case_id].path, task_id=task_id, repair=feedback,
        )
        data = {
            **self._policy(), "task_id": task_id, "round": number, "issue_digest": issue.digest,
            "workspace_digest": workspace.digest, "root_digest": content_digest(str(workspace.root)),
            "backend_digest": tests.backend.digest, "context_digest": context.digest,
            "read_only_sha256": {f.path: f.sha256 for f in self.base.files if f.path != context.path},
        }
        child = child_stream(task_id)
        self.store.append_batch([
            *creation, EventAppend(child, "repair.opened", "repair-host", data),
            EventAppend(self.stream, "repair.opened", "repair-host", data),
        ], expected_heads={
            **heads, **guards, child: GENESIS_HASH, proposal_stream_id(task_id): GENESIS_HASH,
            self.stream: history[-1].event_hash if history else GENESIS_HASH,
        })
        return task_id

    async def submit(self, runtime, provider: Provider | LocalQwen):
        context, _, heads = self._active()
        if provider.live or provider.route != self.harness.model_route or runtime.image_id != self.image_id:
            raise TaskExecutionError("this workflow requires its original offline runtime")
        try:
            return await propose(
                self.store, context, harness=self.harness, runtime=runtime, provider=provider,
                budget=self.budget, candidate_store=self.candidates, expected_heads=heads,
                workflow=self,
            )
        except AdmissionError as exc:
            if str(exc) == "input_budget":
                self.store.append_batch([EventAppend(self.stream, "repair.closed", "repair-host", {
                    "task_id": context.task_id, "outcome": "input_budget",
                    "round": 2 if context.repair else 1, "provider_attempts": 0,
                })], expected_heads={**heads, proposal_stream_id(context.task_id): GENESIS_HASH})
            raise

    def prepare_edit(self, editor: WorkspaceTaskService, *, expires_at: datetime):
        """Resume from private settlement or an existing unconsumed review."""
        context, current, _ = self._active()
        if (editor.tasks.store.database != self.store.database
                or current.payload["workspace_digest"] != editor.client.workspace.digest):
            raise TaskExecutionError("edit host differs from the repair round")
        candidate = self._recover(context)
        if editor.tasks.get_task(context.task_id).state is TaskState.WAITING_APPROVAL:
            self.issues.verify_current(self.issues.read(context.task_id))
            return WorkspaceReviewRecovery(editor).restore(context.task_id).proposal
        return editor.prepare_candidate(
            context, candidate, harness=self.harness, expires_at=expires_at, workflow=self,
        )

    def settle(self, tests: TestExecutionService) -> str:
        """Classify only durable results. Unfinished work cannot release another slot."""
        history = self._history()
        if not history or history[-1].event_type not in {"repair.opened", "repair.testing"}:
            raise TaskExecutionError("round already closed or not started")
        last = history[-1]
        opened = last if last.event_type == "repair.opened" else history[-2]
        data = opened.payload
        task_id = data["task_id"]
        if (tests.tasks.store.database != self.store.database
                or tests.workspace.digest != data["workspace_digest"]
                or tests.backend.digest != data["backend_digest"]):
            raise TaskExecutionError("settlement requires the bound test service")
        streams = (self.issues.tasks.stream_id(task_id), self.issues.stream_id(task_id),
                   proposal_stream_id(task_id), child_stream(task_id))
        guards = {}
        for stream in streams:
            records = self.store.verify_stream(stream)
            guards[stream] = records[-1].event_hash if records else GENESIS_HASH
        feedback_codes = ()
        result = None
        if last.event_type == "repair.opened":
            task = self.issues.tasks.get_task(task_id)
            proposal = self.store.verify_stream(proposal_stream_id(task_id))
            if task.state is TaskState.CANCELLED:
                outcome = "denied"
            elif task.state is TaskState.FAILED:
                events = self.store.verify_stream(self.issues.tasks.stream_id(task_id))
                uncertain = any(e.event_type == "execution.unknown" for e in events)
                outcome = "unknown" if uncertain else "edit_failed"
            elif len(proposal) == 2 and proposal[-1].payload["status"] in {"unknown", "rejected"}:
                outcome = proposal[-1].payload["status"]
            else:
                raise TaskExecutionUnknown("pending or unconfirmed action, do not resubmit")
        else:
            run_id = last.payload["run_id"]
            test, events = tests._read(run_id)
            if (test.action.scope.task_id != task_id or test.snapshot.digest != last.payload["snapshot_digest"]
                    or test.snapshot.workspace_digest != tests.workspace.digest):
                raise TaskExecutionError("test does not belong to the active round")
            guards.update(tests._source_heads(test))
            guards[tests.stream_id(run_id)] = events[-1].event_hash
            guards[test.action.stream_id] = self.store.verify_stream(test.action.stream_id)[-1].event_hash
            result = tests.read_result(run_id)
            outcome = result.status
            if outcome in {"passed", "failed"}:
                tests.snapshots.validate(test.snapshot)
                observed = TestBackendResult.from_dict(result.report["result"])
                assessment = check_development(PUBLIC[self.case_id], observed)
                feedback_codes = assessment.feedback_codes
                outcome = assessment.status
                if outcome == "failed":
                    outcome = "repairable" if data["round"] < self.max_requests else "exhausted"
        record = {
            "feedback_codes": feedback_codes,
            "task_id": task_id, "outcome": outcome, "round": data["round"], "heads": guards,
            "run_id": result.run_id if result else None,
            "evidence_digest": result.evidence_digest if result else None,
        }
        self.store.append_batch([EventAppend(self.stream, "repair.closed", "repair-host", record)],
                                expected_heads={self.stream: last.event_hash, **guards})
        return outcome

    def summary(self) -> dict:
        """Read-only progress and conservative accounting, with no artifact or HTTP reads."""
        from .github_delivery import GitHubDeliveryService

        history = self._history()
        rounds = []
        reservations = 0
        final_test = None
        delivery_id = None
        status = "not_started"
        for event in history:
            data = event.payload
            if event.event_type == "repair.opened":
                task_id = data["task_id"]
                run = self.store.verify_stream(proposal_stream_id(task_id))
                if run:
                    reservations += 1
                report = run[-1].payload if len(run) == 2 else {}
                unknown = None if run else 0
                usage = report.get("usage")
                status = report.get("status", "unconfirmed" if run else "ready")
                rounds.append({
                    "task_id": task_id, "round": data["round"], "proposal_status": status,
                    "reason": report.get("reason"), "outcome": None,
                    "provider_attempts": report.get("provider_attempts", unknown),
                    "live_attempts": report.get("live_attempts", unknown),
                    "elapsed_ms": report.get("elapsed_ms"),
                    "total_tokens": usage["total_tokens"] if usage else None,
                    "estimated_micro_usd": report.get("estimated_micro_usd"),
                    "billed_cost": report.get("billed_cost"),
                })
            elif event.event_type == "repair.testing":
                status = "testing"
                rounds[-1]["test_run_id"] = data["run_id"]
            elif event.event_type == "repair.closed":
                status = data["outcome"]
                rounds[-1]["outcome"] = status
                if status == "passed":
                    final_test = data["run_id"]
            elif event.event_type == "repair.delivery":
                delivery_id = data["run_id"]
                events = self.store.verify_stream(GitHubDeliveryService.stream_id(delivery_id))
                status = {
                    "github.prepared": "delivery_prepared", "github.decision_recorded": "decided",
                    "github.completed": "published", "github.denied": "denied",
                }.get(events[-1].event_type, "unconfirmed")
            else:
                raise TaskExecutionError("invalid repair history")

        def total(key):
            values = [r[key] for r in rounds]
            return sum(values) if values and None not in values else None

        return {
            "status": status, "rounds": rounds, "reserved_slots": reservations,
            "limits": self._policy()["limits"], "final_test_run_id": final_test,
            "delivery_run_id": delivery_id,
            **{key: total(key) for key in (
                "provider_attempts", "live_attempts", "total_tokens",
                "estimated_micro_usd", "billed_cost",
            )},
        }
