"""One-step offline worker. Domain services retain authority over each effect.

A cooperative single writer per state directory keeps the disposable Git
simulation local. The job's CAS is the scheduling boundary for cancellation.
After a process loss, inspect the domain claim before resuming any action.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import fcntl
import json
import os

from aetheros.approvals import ApprovalError
from aetheros.approvals.service import ApprovalInbox
from aetheros.capabilities import CapabilityAdmissionError
from aetheros.effects.gateway import DispatchDenied, DispatchOutcomeUnknown
from aetheros.evaluation import TASKS
from aetheros.evaluation.agent_cases import PUBLIC
from aetheros.tasks import agent_turn
from aetheros.harness import HarnessSpec
from aetheros.integrations.hermes.completion import AdmissionError, MODEL, ProposalBudget, Provider
from aetheros.integrations.hermes.local_qwen import LocalQwen
from aetheros.integrations.hermes.proposal_runtime import DockerProposalRuntime
from aetheros.ledger import ConcurrentAppendError, LedgerIntegrityError
from aetheros.retrieval.host import observe_reads
from aetheros.ledger.models import canonical_json
from aetheros.tasks import TaskExecutionError, TaskExecutionUnknown, TaskState
from aetheros.tasks.proposal_run import proposal_stream_id
from aetheros.tasks.proposal_store import CandidateStore, CandidateStoreError
from aetheros.tasks.repair import RepairWorkflow
from aetheros.tasks.workspace_recovery import WorkspaceReviewRecovery

from .host import REPOSITORY_ID, Workbench, sources
from .queue import TERMINAL
from .agent_evidence import before_edit, evidence

HARNESS = HarnessSpec("workbench", "Propose one complete fix.", model_route="offline-fixture-v1")
LOCAL = HarnessSpec("workbench", "Produce a correct Python 3 fix using straightforward if statements. Preserve the function signature. "
                    "Check edge cases and syntax before responding. Use no Markdown. Give one short explanation and the complete file in the requested JSON.", model_route=LocalQwen.route)
_ACTIONS = {"awaiting_edit": "editing", "awaiting_test": "testing", "awaiting_delivery": "delivering"}


def _expiry():
    return datetime.now(timezone.utc) + timedelta(minutes=30)


def _provider(job):
    case = TASKS[job["case_id"]]
    # Match the public offline trial. No remote completion or independent grade.
    reply = case.reference if case.slug == "pagination" else case.first
    if job["round"] == 2 and case.slug != "timezone":
        reply = case.equivalent

    async def respond(body):
        prompt = json.loads(json.loads(body)["messages"][-1]["content"])
        answer = dict(prompt["reply"], replacement=reply, explanation="Offline fixture candidate.")
        return canonical_json({"model": MODEL, "choices": [{
            "finish_reason": "stop", "message": {"role": "assistant", "content": canonical_json(answer)},
        }]}).encode()

    return Provider(respond)


def _progress(flow, tests):
    summary = flow.summary()
    history = flow.store.verify_stream(flow.stream)
    closed = {e.payload["task_id"]: e.payload for e in history if e.event_type == "repair.closed"}
    rows = []
    for item in summary["rounds"]:
        task_id = item["task_id"]
        task = flow.issues.tasks.get_task(task_id)
        terminal = closed.get(task_id, {})
        run_id = item.get("test_run_id")
        snapshot = result = None
        if run_id:
            test, events = tests._read(run_id)
            snapshot = test.snapshot.digest
            if events[-1].event_type in {"test.completed", "test.unknown", "test.denied"}:
                result = tests.read_result(run_id).status
        rows.append({
            "round": item["round"], "elapsed_ms": item["elapsed_ms"],
            "proposal_status": item["proposal_status"], "edit_status": task.state.value,
            "snapshot_digest": snapshot, "test_status": result, "outcome": item["outcome"],
            "feedback_codes": list(terminal.get("feedback_codes", [])),
            "evidence_digest": terminal.get("evidence_digest"),
        })
    return {
        "base_commit": flow.base.commit_sha, "rounds": rows,
        **{key: summary[key] for key in ("provider_attempts", "total_tokens", "estimated_micro_usd")},
    }


class Worker:
    def __init__(self, host: Workbench, fixture_factory, *, runtime=None):
        self.host = host
        self.harness = agent_turn.HARNESS if host.agent else LOCAL if host.local_model else HARNESS
        self.queue = host.queue
        self.store = host.store
        self.runtime = runtime or DockerProposalRuntime(host.config["image_id"])
        self.fixture_factory = fixture_factory
        self.candidates = CandidateStore(host.root / "candidates")
        self._cached = None

    def _fixture(self, job):
        if self._cached and self._cached[0] == job["id"]:
            return self._cached[1]
        fixture = self.fixture_factory(
            self.host.root / ("git-" + job["id"]), sources(job),
            repository_full_name=job["repository"], repository_id=REPOSITORY_ID,
        )
        if fixture.descriptor != {"type": "local-git-fixture-v1", "network": False}:
            raise ValueError("offline Git simulation required")
        number = job["issue_number"]
        issue = fixture.issues.pop(13)
        issue.update(number=number, id=90000 + number, title=job["title"],
                     body=PUBLIC[job["case_id"]].issue)
        for key in ("url", "html_url"):
            issue[key] = issue[key].rsplit("/", 1)[0] + "/" + str(number)
        fixture.issues[number] = issue
        self._cached = job["id"], fixture
        return fixture

    def step(self, workflow_id):
        """At most one queue transition per poll. Never transport raw errors to a client."""
        lock = os.open(self.host.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
            job = self.queue.read(workflow_id)
            if job["status"] in TERMINAL:
                return False
            try:
                return self._run(job)
            except ConcurrentAppendError:
                # Reconcile the winning transition on the next poll. A persisted
                # attempt without a settlement is never treated as unstarted.
                return False
            except (TaskExecutionUnknown, DispatchOutcomeUnknown):
                return self._finish(job, "unknown", reason="unconfirmed")
            except AdmissionError as error:
                reason = "input_budget" if str(error) == "input_budget" else "proposal_not_admitted"
                return self._finish(job, "blocked", reason=reason)
            except DispatchDenied:
                return self._finish(job, "blocked", reason="dispatch_denied")
            except CandidateStoreError:
                return self._finish(job, "blocked", reason="candidate_unavailable")
            except ApprovalError as error:
                if error.code == "evidence_changed":
                    return self._finish(job, "blocked", reason="evidence_changed")
                return self._finish(job, "blocked", reason="review_unavailable")
            except TaskExecutionError:
                return self._finish(job, "blocked", reason="review_unavailable")
            except LedgerIntegrityError:
                # Loss of the ledger invalidates the scheduler itself.
                raise
            except Exception:
                # Isolate a damaged workspace or missing artifact to this job.
                # Never retry a possibly dispatched effect or expose host errors.
                if job["status"] in _ACTIONS.values():
                    return self._finish(job, "unknown", reason="unconfirmed")
                return self._finish(job, "blocked", reason="host_unavailable")
        finally:
            os.close(lock)

    def _finish(self, job, status, **fields):
        current = self.queue.read(job["id"])
        if current["head"] != job["head"]:
            if not current["cancel_requested"] or current["status"] != job["status"]:
                raise ConcurrentAppendError("worker lost the queue transition")
            job = current
        if job["cancel_requested"] and status not in TERMINAL:
            status = "cancelled"
            fields.update(review_id=None, reason="cancel_requested")
        self.queue.advance(job, status, **fields)
        return True

    def _review(self, job):
        events = self.store.verify_stream(ApprovalInbox.stream_id(job["review_id"]))
        if not events or events[0].payload["reference"] != job["ref"]:
            raise TaskExecutionError("missing review")
        if len(events) == 1:
            if self.host.agent and job["status"] == "awaiting_edit":
                before_edit(self.store, job, self.host.services(job).tests, job["ref"])
            if self.queue.credentials.now() >= datetime.fromisoformat(events[0].payload["expires_at"]):
                return self._finish(job, "blocked", reason="review_expired")
            return False
        inbox = self.host.services(job).inbox
        entry = dict(events[0].payload)
        if (entry["owner_id"] != job["owner_id"] or entry["review_id"] != job["review_id"]
                or not inbox._receipt(entry, inbox._review_history(entry))):
            raise TaskExecutionError("approval receipt not bound")
        # Cancellation must win if committed before this scheduling decision.
        self.queue.advance(job, _ACTIONS[job["status"]])
        return True

    def _run(self, job):
        stage = job["status"]
        # An active execution may already have committed before a cancellation
        # arrived. Recover its actual result first, never fabricate a rollback.
        if job["cancel_requested"] and stage not in _ACTIONS.values() and stage != "proposing":
            return self._finish(job, "cancelled", reason="cancel_requested")
        if stage in ("queued", "repairing"):
            self.queue.advance(job, "proposing", ref=None)
            return True
        if stage in _ACTIONS:
            return self._review(job)
        fixture = self._fixture(job)
        services = self.host.services(job, fixture=fixture)
        connector = services.delivery.connector
        base = connector.read_base("main", tuple(sources(job)))
        flow = RepairWorkflow(
            services.delivery.issues, self.candidates, base, self.harness, job["owner_id"], job["id"],
            job["issue_number"], job["case_id"], self.host.config["image_id"],
            budget=ProposalBudget(wall_seconds=120 if self.host.local_model else 60),
        )
        tests, editor, delivery = services.tests, services.editor, services.delivery

        def finish(status, **fields):
            return self._finish(job, status, **_progress(flow, tests), **fields)

        def await_review(kind, ref):
            if self.queue.read(job["id"])["cancel_requested"]:
                return finish("cancelled", reason="cancel_requested")
            key = "github" if kind == "delivery" else kind
            try:
                review_id = services.inbox.register(
                    key, ref, expected_heads={self.queue.stream_id(job["id"]): job["head"]},
                )
            except ApprovalError:
                if self.queue.read(job["id"])["cancel_requested"]:
                    return finish("cancelled", reason="cancel_requested")
                raise
            return finish("awaiting_" + kind, review_id=review_id, ref=ref)

        ref = job["ref"]
        if stage == "proposing":
            task_id = flow.begin(tests, repair=job["round"] == 2)
            stream = proposal_stream_id(task_id)
            run = self.store.verify_stream(stream)
            if not run:
                if self.queue.read(job["id"])["cancel_requested"]:
                    return finish("cancelled", reason="cancel_requested")
                if self.host.agent:
                    provider = agent_turn.AgentProvider(lambda: self.queue.read(job["id"])["cancel_requested"])

                    def observed(action):
                        nonlocal job
                        job = self.queue.record_read(job, action)

                    with observe_reads(observed):
                        asyncio.run(flow.submit(self.runtime, provider))
                else:
                    provider = LocalQwen() if self.host.local_model else _provider(job)
                    asyncio.run(flow.submit(self.runtime, provider))
                run = self.store.verify_stream(stream)
            if len(run) != 2:
                return finish("unknown", reason="unconfirmed")
            if self.queue.read(job["id"])["cancel_requested"]:
                return finish("cancelled", reason="cancel_requested")
            if run[-1].payload["status"] != "accepted":
                if self.store.verify_stream(flow.stream)[-1].event_type == "repair.opened":
                    flow.settle(tests)
                state = "unknown" if run[-1].payload["status"] == "unknown" else "blocked"
                return finish(state, reason=run[-1].payload["reason"])
            flow.prepare_edit(editor, expires_at=_expiry())
            return await_review("edit", task_id)

        if self.host.agent:
            evidence(self.store, job)
        if stage == "editing":
            state = self.host.tasks.get_task(ref).state
            if state is TaskState.WAITING_APPROVAL:
                if job["cancel_requested"]:
                    return finish("cancelled", reason="cancel_requested")
                try:
                    original = WorkspaceReviewRecovery(editor).restore(ref)
                    if self.host.agent and original.approval.status == "approved":
                        before_edit(self.store, job, tests, ref)
                    state = editor.execute(original.proposal, original.approval).task.state
                except CapabilityAdmissionError:
                    # A revoked pin prevents the claim. After a claim the editor
                    # converts any uncertain execution to TaskExecutionUnknown.
                    return finish("blocked", reason="dispatch_denied")
            if state is TaskState.COMPLETED:
                return finish("preparing_test")
            if state in (TaskState.CANCELLED, TaskState.FAILED):
                terminal = self.store.verify_stream(flow.stream)[-1]
                outcome = (flow.settle(tests) if terminal.event_type == "repair.opened"
                           else terminal.payload["outcome"])
                return finish("failed" if outcome == "edit_failed" else outcome, reason=outcome)
            return finish("unknown", reason="unconfirmed")

        if stage == "preparing_test":
            latest = self.store.verify_stream(flow.stream)[-1]
            if latest.event_type == "repair.testing":
                test = tests.restore(latest.payload["run_id"])
            else:
                test = tests.prepare(ref, harness=self.harness, expires_at=_expiry())
            return await_review("test", test.run_id)

        if stage == "testing":
            test, events = tests._read(ref)
            if events[-1].event_type == "test.decision_recorded":
                if job["cancel_requested"]:
                    return finish("cancelled", reason="cancel_requested")
                try:
                    tests.execute(test, tests.decision(ref))
                except TaskExecutionUnknown:
                    # A confirmed UNKNOWN event may already exist. Reconcile it below.
                    pass
            latest = self.store.verify_stream(flow.stream)[-1]
            outcome = (flow.settle(tests) if latest.event_type == "repair.testing"
                       else latest.payload["outcome"])
            if outcome == "passed":
                return finish("preparing_delivery")
            if outcome == "repairable":
                return finish("repairing")
            return finish(outcome if outcome in TERMINAL else "failed", reason=outcome)

        if stage == "preparing_delivery":
            latest = self.store.verify_stream(flow.stream)[-1]
            if latest.event_type == "repair.delivery":
                plan = delivery.restore(latest.payload["run_id"])
            else:
                plan = delivery.prepare(
                    ref, harness=self.harness, base_branch="main", title=job["title"],
                    body="Reviewed offline repair with development test evidence.",
                    commit_message="fix: " + job["case_id"], author_name="AetherOS Fixture",
                    author_email="fixture@example.invalid", expires_at=_expiry(),
                )
            return await_review("delivery", plan.run_id)

        if stage == "delivering":
            plan, events = delivery._read(ref)
            if events[-1].event_type == "github.decision_recorded":
                if job["cancel_requested"]:
                    return finish("cancelled", reason="cancel_requested")
                result = delivery.execute(plan, delivery.decision(ref))
            else:
                result = delivery.read_result(ref)
            if result.status == "published":
                return finish("published", draft_commit=plan.plan.commit_sha)
            return finish(result.status if result.status in TERMINAL else "failed",
                          reason=result.status)
        raise TaskExecutionError("unknown stage")
