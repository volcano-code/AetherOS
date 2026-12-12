"""Approved, one-attempt draft PR delivery of a tested workspace replacement.

This host workflow extends the existing Effect Kernel; it is not a model tool,
an authentication service, or a retry queue. Remote observations never rewrite
an uncertain attempt or authorize another write.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any
from uuid import uuid4

from aetheros.delivery.artifacts import DeliveryArtifactStore
from aetheros.effects import EffectStatus
from aetheros.effects.coordinator import _snapshot_from_events
from aetheros.effects.gateway import (
    DispatchDenied, DispatchGateway, DispatchScope, Outcome, PreparedDispatch,
    ToolIdentity, content_digest,
)
from aetheros.harness import HarnessSpec
from aetheros.integrations.github import (
    GitHubConnector, GitHubDeliveryPlan, GitHubObservation, GitHubPublication,
)
from aetheros.ledger import EventAppend, GENESIS_HASH
from aetheros.ledger.models import canonical_json, freeze_json, utc_timestamp
from aetheros.security.approval import ApprovalRequest, ApprovalStatus
from aetheros.security.decision import DecisionWritePlan
from aetheros.tasks.orchestrator import TaskExecutionError, TaskExecutionUnknown
from aetheros.tasks.github_issue import GitHubIssueService, validate_issue_reference
from aetheros.tasks.test_execution import TestExecutionService
from aetheros.testing.evidence import canonical_run_id

_SOURCE_FIELDS = {
    "test_run_id", "test_run_head", "test_effect_head", "test_action_digest",
    "test_evidence_digest", "source_task_id", "source_task_head", "source_effect_id",
    "source_effect_head", "source_artifact_digest", "workspace_digest", "snapshot_digest",
    "revision",
}
_SCHEMA = {
    "version": 1, "name": "aetheros_github_create_draft_pr",
    "operation": "one-tested-text-replacement", "draft": True,
    "replay": False, "update_existing_ref": False,
}
_ISSUE_SCHEMA = {
    **_SCHEMA, "version": 2, "source_issue": "immutable-owner-selected-binding",
    "issue_freshness": "before-each-mutation",
}
_TERMINAL = {"github.completed", "github.denied", "github.unknown"}
_STAGES = ("blob", "tree", "commit", "branch", "pull_request")


@dataclass(frozen=True, slots=True)
class GitHubDeliveryProposal:
    action: PreparedDispatch
    plan: GitHubDeliveryPlan
    review_digest: str

    @property
    def run_id(self) -> str:
        return self.action.effect_id

    @property
    def approval_request(self) -> ApprovalRequest:
        return ApprovalRequest(
            "github-approval:" + self.run_id, self.action.scope.approver_id,
            self.action.action_digest,
        )


@dataclass(frozen=True, slots=True)
class GitHubDeliveryResult:
    run_id: str
    status: str
    evidence_digest: str | None = None
    publication: Mapping[str, Any] | None = None

    def __post_init__(self) -> None:
        if self.publication is not None:
            object.__setattr__(self, "publication", freeze_json(self.publication))

    def to_dict(self) -> dict[str, Any]:
        return json.loads(canonical_json({
            "run_id": self.run_id, "status": self.status,
            "evidence_digest": self.evidence_digest, "publication": self.publication,
        }))


def _arguments(run_id, plan, source):
    return {
        "run_id": run_id, "source": source, "plan_digest": plan.digest,
        "connector_digest": plan.connector_digest,
        "repository_full_name": plan.base.repository_full_name,
        "repository_id": plan.base.repository_id, "base_branch": plan.base.base_branch,
        "base_commit_sha": plan.base.commit_sha, "tree_sha": plan.tree_sha,
        "commit_sha": plan.commit_sha, "head_branch": plan.head_branch,
    }


def _payload(action, plan):
    return {
        "version": 2 if "issue" in action.arguments["source"] else 1,
        "action": {
            "effect_id": action.effect_id, "scope": asdict(action.scope),
            "tool": asdict(action.tool), "arguments": action.copy_arguments(),
            "expires_at": utc_timestamp(action.expires_at),
        },
        "plan": plan.to_dict(),
    }


def _decode(payload, review_digest):
    try:
        if (
            set(payload) != {"version", "action", "plan"}
            or type(payload["version"]) is not int or payload["version"] not in {1, 2}
            or type(review_digest) is not str
            or re.fullmatch(r"[0-9a-f]{64}", review_digest) is None
        ):
            raise ValueError
        value = payload["action"]
        if set(value) != {"effect_id", "scope", "tool", "arguments", "expires_at"}:
            raise ValueError
        action = PreparedDispatch(
            value["effect_id"], DispatchScope(**value["scope"]), ToolIdentity(**value["tool"]),
            value["arguments"], datetime.fromisoformat(value["expires_at"]),
        )
        plan = GitHubDeliveryPlan.from_dict(payload["plan"])
        canonical_run_id(action.effect_id)
        source = action.arguments["source"]
        fields = _SOURCE_FIELDS | {"issue"} if payload["version"] == 2 else _SOURCE_FIELDS
        if not isinstance(source, Mapping) or set(source) != fields:
            raise ValueError
        if payload["version"] == 2:
            validate_issue_reference(source["issue"])
            reference = source["issue"]
            if (
                reference["task_id"] != source["source_task_id"]
                or reference["user_id"] != action.scope.approver_id
                or reference["harness_digest"] != action.scope.harness_digest
                or reference["repository_id"] != plan.base.repository_id
                or reference["repository_full_name"] != plan.base.repository_full_name
                or not plan.body.endswith(_issue_footer(source) + (
                    f"\n\n<!-- aetheros-delivery:{action.effect_id} -->"
                ))
            ):
                raise ValueError
        canonical_run_id(source["test_run_id"])
        for key, item in source.items():
            if key == "issue":
                continue
            if key in {"test_run_id", "source_task_id", "source_effect_id"}:
                if (
                    type(item) is not str or not item.strip() or len(item) > 256
                    or any(ord(char) < 32 for char in item)
                ):
                    raise ValueError
            elif re.fullmatch(
                r"sha256:[0-9a-f]{64}" if key == "test_action_digest" else r"[0-9a-f]{64}",
                item,
            ) is None:
                raise ValueError
        if (
            plan.run_id != action.effect_id or action.scope.execution_id != action.effect_id
            or action.scope.task_id != source["source_task_id"]
            or action.scope.origin != "aetheros.github_delivery"
            or action.scope.profile_id != "github:create-draft-pr"
            or action.tool != ToolIdentity(
                _SCHEMA["name"], content_digest(_ISSUE_SCHEMA if payload["version"] == 2 else _SCHEMA),
                plan.connector_digest,
            )
            or canonical_json(action.arguments)
            != canonical_json(_arguments(action.effect_id, plan, source))
            or canonical_json(payload) != canonical_json(_payload(action, plan))
        ):
            raise ValueError
        return GitHubDeliveryProposal(action, plan, review_digest)
    except (ValueError, TypeError, KeyError, AttributeError):
        raise TaskExecutionError("invalid persisted GitHub delivery review") from None


def _issue_footer(source):
    reference = source["issue"]
    return (
        "\n\n### AetherOS source and test evidence\n\n"
        f"Source Issue: {reference['issue_url']}\n\n"
        f"Issue snapshot SHA-256: `{reference['issue_digest']}`\n\n"
        f"Test evidence SHA-256: `{source['test_evidence_digest']}`"
    )


class GitHubDeliveryService:
    """Publish one approved draft PR from a durably passed test run.

    The original edit and test streams remain unchanged. Source text, PR text,
    and raw test output stay in private stores. Only identities, digests, and
    closed protocol status fields enter delivery/progress/observation streams.
    """

    def __init__(
        self, tests: TestExecutionService, review_store: DeliveryArtifactStore,
        result_store: DeliveryArtifactStore, connector: GitHubConnector, *,
        issue_service: GitHubIssueService | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.tests = tests
        self.tasks = tests.tasks
        self.reviews = review_store
        self.results = result_store
        self.connector = connector
        self.issues = issue_service
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        if issue_service is not None and issue_service.tasks.store is not self.tasks.store:
            raise ValueError("Issue intake and delivery must use the same ledger connection")
        if review_store.root == result_store.root:
            raise ValueError("delivery reviews and results require separate stores")
        private_stores = [review_store, result_store]
        if issue_service is not None:
            private_stores.append(issue_service.artifacts)
        for store in private_stores:
            if store.root == tests.workspace.root or store.root.is_relative_to(tests.workspace.root):
                raise ValueError("delivery stores must be outside the editable workspace")

    @staticmethod
    def stream_id(run_id: str) -> str:
        return "github-delivery:" + canonical_run_id(run_id)

    @staticmethod
    def steps_stream_id(run_id: str) -> str:
        return "github-steps:" + canonical_run_id(run_id)

    @staticmethod
    def observations_stream_id(run_id: str) -> str:
        return "github-observations:" + canonical_run_id(run_id)

    def _event(self, run_id, kind, payload, *, actor_id=None):
        return EventAppend(self.stream_id(run_id), kind, actor_id or self.tasks.actor_id, payload)

    def _provenance(self, test_run_id, harness_digest):
        test, events = self.tests._read(test_run_id)
        result = self.tests.read_result(test_run_id)
        if (
            result.status != "passed" or result.report is None
            or result.evidence_digest is None
            or test.action.scope.harness_digest != harness_digest
            or events[-1].event_type != "test.completed"
        ):
            raise TaskExecutionError("GitHub delivery requires settled passed tests and exact Harness")
        source_heads = self.tests._source_heads(test)
        task, artifact, task_head, effect_head = self.tests._source(
            test.action.scope.task_id, harness_digest,
        )
        effect_events = self.tasks.store.verify_stream(test.action.stream_id)
        effect = _snapshot_from_events(effect_events, test.action.stream_id, test.run_id)
        if (
            effect is None or effect.status is not EffectStatus.SUCCEEDED
            or effect.action_digest != test.action.action_digest
        ):
            raise TaskExecutionError("test effect lacks durable success")
        source = {
            "test_run_id": test_run_id, "test_run_head": events[-1].event_hash,
            "test_effect_head": effect_events[-1].event_hash,
            "test_action_digest": test.action.action_digest,
            "test_evidence_digest": result.evidence_digest,
            "source_task_id": task.task_id, "source_task_head": task_head,
            "source_effect_id": artifact.proposal.action.effect_id,
            "source_effect_head": effect_head, "source_artifact_digest": artifact.digest,
            "workspace_digest": test.snapshot.workspace_digest,
            "snapshot_digest": test.snapshot.digest, "revision": test.snapshot.revision,
        }
        heads = {
            **source_heads, self.tests.stream_id(test_run_id): events[-1].event_hash,
            test.action.stream_id: effect_events[-1].event_hash,
        }
        issue_stream = GitHubIssueService.stream_id(task.task_id)
        association = self.tasks.store.verify_stream(issue_stream)
        if association:
            if self.issues is None:
                raise TaskExecutionError("Issue-linked tasks require their admitted source service")
            binding = self.issues.read(task.task_id)
            if (
                binding.user_id != task.user_id or binding.harness_digest != harness_digest
                or binding.ledger_head != association[-1].event_hash
                or binding.client_digest != self.issues.client.digest
                or binding.issue.repository_id != self.connector.repository_id
                or binding.issue.repository_full_name != self.connector.repository_full_name
            ):
                raise DispatchDenied("Issue binding differs from the task or delivery repository policy")
            source["issue"] = binding.reference
            heads[issue_stream] = binding.ledger_head
        else:
            # Bind absence too: an out-of-band association cannot appear between
            # source inspection and claim without invalidating the CAS.
            heads[issue_stream] = GENESIS_HASH
        return test, artifact, source, heads

    def _verify_current_issue(self, source):
        reference = source.get("issue")
        if reference is None:
            return
        if self.issues is None:
            raise DispatchDenied("Issue-linked delivery requires its source reader")
        binding = self.issues.read(reference["task_id"])
        if canonical_json(binding.reference) != canonical_json(reference):
            raise TaskExecutionError("Issue binding changed since delivery approval")
        self.issues.verify_current(binding)

    @staticmethod
    def _match_files(test, artifact, base, replacement, path):
        preview = artifact.proposal.preview
        snapshot_files = {item.path: item for item in test.snapshot.files}
        base_files = {item.path: item for item in base.files}
        if (
            set(base_files) != set(snapshot_files)
            or len(base_files) != len(base.files)
            or path != preview.edit.path
            or preview.edit.path not in snapshot_files
            or replacement != preview.edit.replacement
            or hashlib.sha256(replacement.encode("utf-8")).hexdigest() != preview.after_digest
            or snapshot_files[preview.edit.path].sha256 != preview.after_digest
        ):
            raise TaskExecutionError("delivery contents differ from the reviewed tested replacement")
        for path, item in base_files.items():
            expected = preview.before_digest if path == preview.edit.path else snapshot_files[path].sha256
            if item.sha256 != expected or item.mode not in {"100644", "100755"}:
                raise TaskExecutionError("GitHub parent differs from a tested or reviewed source file")

    def _source_heads(self, proposal):
        test, artifact, source, heads = self._provenance(
            proposal.action.arguments["source"]["test_run_id"],
            proposal.action.scope.harness_digest,
        )
        if (
            canonical_json(source) != canonical_json(proposal.action.arguments["source"])
            or test.action.scope.approver_id != proposal.action.scope.approver_id
            or test.action.scope.hermes_session_id != proposal.action.scope.hermes_session_id
        ):
            raise TaskExecutionError("delivery source or test evidence changed after review")
        self._match_files(test, artifact, proposal.plan.base, proposal.plan.replacement, proposal.plan.path)
        return test, heads

    def prepare(
        self, test_run_id: str, *, harness: HarnessSpec, base_branch: str, title: str,
        body: str, commit_message: str, author_name: str, author_email: str,
        expires_at: datetime,
    ) -> GitHubDeliveryProposal:
        test, artifact, source, _ = self._provenance(test_run_id, harness.digest)
        self._verify_current_issue(source)
        self.tests.snapshots.validate(test.snapshot)
        connector = self.connector
        descriptor = connector.descriptor
        if connector.digest != content_digest(descriptor):
            raise DispatchDenied("GitHub connector policy is inconsistent")
        run_id = str(uuid4())
        base = connector.read_base(base_branch, tuple(item.path for item in test.snapshot.files))
        replacement = artifact.proposal.preview.edit.replacement
        self._match_files(test, artifact, base, replacement, artifact.proposal.preview.edit.path)
        plan = connector.build_plan(
            base, run_id=run_id,
            replacements={artifact.proposal.preview.edit.path: replacement},
            title=title, body=body + (_issue_footer(source) if "issue" in source else ""),
            commit_message=commit_message,
            author_name=author_name, author_email=author_email, committed_at=self._clock(),
        )
        if plan.connector_digest != connector.digest or connector.digest != self.connector.digest:
            raise DispatchDenied("GitHub connector policy changed during preparation")
        scope = DispatchScope(
            self.tasks.actor_id, test.action.scope.approver_id, test.action.scope.task_id,
            run_id, test.action.scope.hermes_session_id, "github:create-draft-pr",
            harness.digest, "aetheros.github_delivery",
        )
        action = PreparedDispatch(
            run_id, scope, ToolIdentity(
                _SCHEMA["name"], content_digest(_ISSUE_SCHEMA if "issue" in source else _SCHEMA),
                connector.digest,
            ),
            _arguments(run_id, plan, source), expires_at,
        )
        gateway = DispatchGateway(self.tasks.store, scope, clock=self._clock)
        intent = gateway.intent_event(action)
        review_digest = self.reviews.save(run_id, _payload(action, plan))
        proposal = _decode(self.reviews.load(run_id, expected_digest=review_digest).payload, review_digest)
        test, heads = self._source_heads(proposal)
        self.tests.snapshots.validate(test.snapshot)
        from .repair_policy import bind_delivery

        parent, guards = bind_delivery(self.tasks.store, proposal)
        self.tasks.store.append_batch([
            *parent, intent, self._event(run_id, "github.prepared", {
                "version": 1, "run_id": run_id, "review_digest": review_digest,
                "action_digest": action.action_digest, "plan_digest": plan.digest,
                "test_run_id": test_run_id,
            }),
        ], expected_heads={
            **guards, **heads, action.stream_id: GENESIS_HASH, self.stream_id(run_id): GENESIS_HASH,
            self.steps_stream_id(run_id): GENESIS_HASH,
        })
        return proposal

    @staticmethod
    def _claim(proposal):
        return {
            "run_id": proposal.run_id, "action_digest": proposal.action.action_digest,
            "plan_digest": proposal.plan.digest, "review_digest": proposal.review_digest,
        }

    @staticmethod
    def _decision(proposal, approval):
        request = proposal.approval_request
        if (
            not isinstance(approval, ApprovalRequest)
            or approval.request_id != request.request_id or approval.user_id != request.user_id
            or approval.decided_by != request.user_id
            or approval.action_digest != request.action_digest
            or approval.status not in {ApprovalStatus.APPROVED, ApprovalStatus.DENIED}
        ):
            raise DispatchDenied("delivery decision must bind the exact request and host owner")
        return {
            "run_id": proposal.run_id, "request_id": approval.request_id,
            "user_id": approval.user_id, "action_digest": approval.action_digest,
            "status": approval.status.value, "decided_by": approval.decided_by,
        }

    def _read(self, run_id):
        events = self.tasks.store.verify_stream(self.stream_id(run_id))
        if not events or events[0].event_type != "github.prepared":
            raise TaskExecutionError("delivery has no persisted review")
        data = events[0].payload
        try:
            artifact = self.reviews.load(run_id, expected_digest=data["review_digest"])
            proposal = _decode(artifact.payload, artifact.digest)
            if type(data.get("version")) is not int or dict(data) != {
                "version": 1, "run_id": run_id, "review_digest": artifact.digest,
                "action_digest": proposal.action.action_digest, "plan_digest": proposal.plan.digest,
                "test_run_id": proposal.action.arguments["source"]["test_run_id"],
            } or proposal.run_id != run_id:
                raise ValueError
        except (ValueError, TypeError, KeyError):
            raise TaskExecutionError("delivery reference differs from its private review") from None
        allowed = {"github.prepared", "github.decision_recorded", "github.claimed", *_TERMINAL}
        kinds = [event.event_type for event in events]
        if (
            any(kind not in allowed for kind in kinds)
            or any(kinds.count(kind) > 1 for kind in allowed)
            or sum(kind in _TERMINAL for kind in kinds) > 1
            or any(kind in _TERMINAL for kind in kinds[:-1])
        ):
            raise TaskExecutionError("invalid delivery event history")
        decision = None
        claimed = False
        for event in events[1:]:
            value = event.payload
            if value.get("run_id") != run_id:
                raise TaskExecutionError("delivery history contains another run identity")
            if event.event_type == "github.decision_recorded":
                try:
                    decision = ApprovalRequest(
                        value["request_id"], value["user_id"], value["action_digest"],
                        ApprovalStatus(value["status"]), value["decided_by"],
                    )
                    if claimed or self._decision(proposal, decision) != dict(value):
                        raise ValueError
                except (KeyError, TypeError, ValueError):
                    raise TaskExecutionError("invalid delivery decision history") from None
            elif event.event_type == "github.claimed":
                if (
                    decision is None or decision.status is not ApprovalStatus.APPROVED
                    or dict(value) != self._claim(proposal)
                ):
                    raise TaskExecutionError("delivery claim lacks its exact owner decision")
                claimed = True
            elif event.event_type == "github.denied":
                if (
                    claimed or decision is None or decision.status is not ApprovalStatus.DENIED
                    or dict(value) != {"run_id": run_id}
                ):
                    raise TaskExecutionError("invalid delivery denial")
            elif not claimed:
                raise TaskExecutionError("delivery outcome lacks a claim")
        return proposal, events

    def _pending(self, proposal):
        stored, events = self._read(proposal.run_id)
        if (
            proposal.review_digest != stored.review_digest
            or canonical_json(_payload(proposal.action, proposal.plan))
            != canonical_json(_payload(stored.action, stored.plan))
        ):
            raise TaskExecutionError("delivery differs from the persisted review")
        if any(event.event_type in {*_TERMINAL, "github.claimed"} for event in events):
            raise TaskExecutionError("delivery is already claimed or terminal; it cannot replay")
        if (
            proposal.action.scope.principal_id != self.tasks.actor_id
            or proposal.plan.connector_digest != self.connector.digest
        ):
            raise DispatchDenied("delivery host or connector policy changed")
        test, heads = self._source_heads(proposal)
        self.tests.snapshots.validate(test.snapshot)
        effect_events = self.tasks.store.verify_stream(proposal.action.stream_id)
        effect = _snapshot_from_events(effect_events, proposal.action.stream_id, proposal.run_id)
        if (
            effect is None or effect.status is not EffectStatus.INTENT_RECORDED
            or effect.action_digest != proposal.action.action_digest
        ):
            raise TaskExecutionError("delivery has already received execution authority")
        return events, {
            **heads, self.stream_id(proposal.run_id): events[-1].event_hash,
            proposal.action.stream_id: effect_events[-1].event_hash,
            self.steps_stream_id(proposal.run_id): GENESIS_HASH,
        }

    def restore(self, run_id: str) -> GitHubDeliveryProposal:
        proposal, _ = self._read(run_id)
        self._pending(proposal)
        return proposal

    def decision(self, run_id: str) -> ApprovalRequest | None:
        _, events = self._read(run_id)
        for event in events:
            if event.event_type == "github.decision_recorded":
                value = event.payload
                return ApprovalRequest(
                    value["request_id"], value["user_id"], value["action_digest"],
                    ApprovalStatus(value["status"]), value["decided_by"],
                )
        return None

    def _decision_events(self, proposal, approval, events):
        payload = self._decision(proposal, approval)
        prior = [event for event in events if event.event_type == "github.decision_recorded"]
        if prior:
            if dict(prior[0].payload) != payload:
                raise DispatchDenied("durable delivery decision cannot be replaced")
            return []
        return [self._event(proposal.run_id, "github.decision_recorded", payload,
                            actor_id=approval.decided_by)]

    def plan_decision(self, proposal, approval) -> DecisionWritePlan:
        """Return guarded decision events without publishing or issuing authority."""
        events, heads = self._pending(proposal)
        pending = self._decision_events(proposal, approval, events)
        return DecisionWritePlan(tuple(pending), heads)

    def record_decision(self, proposal, approval) -> None:
        plan = self.plan_decision(proposal, approval)
        if plan.events:
            self.tasks.store.append_batch(plan.events, expected_heads=plan.expected_heads)

    def _guard(self, proposal, claim_head):
        if proposal.plan.connector_digest != self.connector.digest:
            raise DispatchDenied("GitHub connector policy changed after approval")
        _, heads = self._source_heads(proposal)
        _, events = self._read(proposal.run_id)
        if events[-1].event_type != "github.claimed" or events[-1].event_hash != claim_head:
            raise TaskExecutionError("delivery no longer owns its claim")
        steps = self._read_steps(proposal)
        return {
            **heads, self.stream_id(proposal.run_id): claim_head,
            self.steps_stream_id(proposal.run_id): steps[-1].event_hash if steps else GENESIS_HASH,
        }

    @staticmethod
    def _validate_step(proposal, data, index):
        if not isinstance(data, Mapping) or set(data) != {"stage", "phase", "expected_sha", "pr_number"}:
            raise TaskExecutionError("invalid GitHub progress record")
        if index >= len(_STAGES) * 2:
            raise TaskExecutionError("GitHub mutation budget exceeded")
        stage = _STAGES[index // 2]
        expected = {
            "blob": proposal.plan.blob_sha, "tree": proposal.plan.tree_sha,
            "commit": proposal.plan.commit_sha, "branch": proposal.plan.commit_sha,
            "pull_request": None,
        }[stage]
        if (
            data["stage"] != stage or data["phase"] != ("before" if index % 2 == 0 else "after")
            or data["expected_sha"] != expected
            or (data["pr_number"] is not None and not (
                stage == "pull_request" and data["phase"] == "after"
                and type(data["pr_number"]) is int and data["pr_number"] > 0
            ))
            or (stage == "pull_request" and data["phase"] == "after" and data["pr_number"] is None)
        ):
            raise TaskExecutionError("GitHub progress does not match the approved sequence")

    def _read_steps(self, proposal):
        events = self.tasks.store.verify_stream(self.steps_stream_id(proposal.run_id))
        for index, event in enumerate(events):
            data = dict(event.payload)
            if (
                event.event_type != "github.step"
                or data.pop("run_id", None) != proposal.run_id
                or data.pop("action_digest", None) != proposal.action.action_digest
            ):
                raise TaskExecutionError("GitHub progress identity differs from the approved attempt")
            self._validate_step(proposal, data, index)
        return events

    def _progress(self, proposal, claim_head, data):
        stream = self.steps_stream_id(proposal.run_id)
        events = self._read_steps(proposal)
        self._validate_step(proposal, data, len(events))
        if data["phase"] == "before":
            now = self._clock()
            utc_timestamp(now)
            if now >= proposal.action.expires_at:
                raise DispatchDenied("delivery approval expired before the next remote mutation")
            self._verify_current_issue(proposal.action.arguments["source"])
        self.tasks.store.append_batch([EventAppend(
            stream, "github.step", self.tasks.actor_id,
            {"run_id": proposal.run_id, "action_digest": proposal.action.action_digest, **data},
        )], expected_heads={
            **self._guard(proposal, claim_head), stream: events[-1].event_hash if events else GENESIS_HASH,
        })
        # SQLite may have waited for another writer. A durable before marker
        # must not let an expired approval start the next provider request.
        if data["phase"] == "before":
            now = self._clock()
            utc_timestamp(now)
            if now >= proposal.action.expires_at:
                raise DispatchDenied("delivery approval expired while recording its mutation")

    @staticmethod
    def _publication(proposal, data):
        result = GitHubPublication.from_dict(data)
        if (
            result.run_id != proposal.run_id or result.tree_sha != proposal.plan.tree_sha
            or result.commit_sha != proposal.plan.commit_sha
            or result.head_branch != proposal.plan.head_branch
            or (result.pr_number is not None and result.pr_url != (
                f"https://github.com/{proposal.plan.base.repository_full_name}/pull/{result.pr_number}"
            ))
        ):
            raise TaskExecutionError("GitHub result differs from its approved target")
        return result

    def _report(self, proposal, publication, *, completed_at=None):
        steps = self._read_steps(proposal)
        if publication.status == "published" and (
            len(steps) != len(_STAGES) * 2
            or steps[-1].payload["pr_number"] != publication.pr_number
        ):
            raise TaskExecutionError("GitHub success lacks its exact complete mutation journal")
        if publication.status == "rejected" and steps:
            raise TaskExecutionError("GitHub cannot reject after a mutation may have started")
        source = proposal.action.arguments["source"]
        return {
            "version": 2 if "issue" in source else 1, "run_id": proposal.run_id,
            "action_digest": proposal.action.action_digest, "plan_digest": proposal.plan.digest,
            "connector_digest": proposal.plan.connector_digest,
            "test_run_id": proposal.action.arguments["source"]["test_run_id"],
            "test_evidence_digest": proposal.action.arguments["source"]["test_evidence_digest"],
            "progress_head": steps[-1].event_hash if steps else GENESIS_HASH,
            "progress_count": len(steps), "publication": publication.to_dict(),
            "completed_at": completed_at if completed_at is not None else utc_timestamp(self._clock()),
            **({"issue": source["issue"]} if "issue" in source else {}),
        }

    @staticmethod
    def _summary(proposal, status, evidence_digest):
        source = proposal.action.arguments["source"]
        return {
            "run_id": proposal.run_id, "status": status, "evidence_digest": evidence_digest,
            "action_digest": proposal.action.action_digest, "plan_digest": proposal.plan.digest,
            "test_evidence_digest": proposal.action.arguments["source"]["test_evidence_digest"],
            **({"issue_digest": source["issue"]["issue_digest"]} if "issue" in source else {}),
        }

    def execute(self, proposal, approval) -> GitHubDeliveryResult:
        events, heads = self._pending(proposal)
        pending = self._decision_events(proposal, approval, events)
        action = proposal.action
        initial = DispatchGateway(self.tasks.store, action.scope, clock=self._clock)
        if approval.status is ApprovalStatus.DENIED:
            pending.append(self._event(proposal.run_id, "github.denied", {"run_id": proposal.run_id},
                                       actor_id=approval.decided_by))
            self.tasks.store.append_batch(pending, expected_heads=heads)
            return GitHubDeliveryResult(proposal.run_id, "denied")
        initial.validate_approval(action, approval)
        self._verify_current_issue(action.arguments["source"])
        pending.append(self._event(proposal.run_id, "github.claimed", self._claim(proposal)))
        claim_head = self.tasks.store.append_batch(pending, expected_heads=heads)[-1].event_hash
        gateway = DispatchGateway(self.tasks.store, action.scope, clock=self._clock,
                                  guard=lambda: self._guard(proposal, claim_head))
        evidence_digest = None
        try:
            permit = gateway.issue_permit(action, approval)

            def invoke(arguments):
                nonlocal evidence_digest
                if canonical_json(arguments) != canonical_json(action.arguments):
                    raise DispatchDenied("delivery invocation differs from approval")
                stored, _ = self._read(proposal.run_id)
                if stored.review_digest != proposal.review_digest:
                    raise TaskExecutionError("delivery review changed before invocation")
                test, _ = self._source_heads(proposal)
                self.tests.snapshots.validate(test.snapshot)
                runner = self.connector
                if runner.digest != proposal.plan.connector_digest:
                    raise DispatchDenied("GitHub policy changed before invocation")
                publication = runner.publish(
                    proposal.plan,
                    progress=lambda value: self._progress(proposal, claim_head, value),
                )
                if not isinstance(publication, GitHubPublication):
                    raise TypeError("GitHub connector must return typed publication evidence")
                publication = self._publication(proposal, publication.to_dict())
                evidence_digest = self.results.save(proposal.run_id, self._report(proposal, publication))
                return self._summary(proposal, publication.status, evidence_digest)

            summary = gateway.dispatch(action, permit, invoke, classify_result=lambda value: {
                "published": Outcome.SUCCEEDED, "rejected": Outcome.FAILED,
                "unknown": Outcome.UNKNOWN,
            }[value["status"]])
            effect_events = self.tasks.store.verify_stream(action.stream_id)
            effect = _snapshot_from_events(effect_events, action.stream_id, proposal.run_id)
            expected = EffectStatus.SUCCEEDED if summary["status"] == "published" else EffectStatus.FAILED
            if (
                effect is None or effect.status is not expected
                or effect.result_digest != "sha256:" + content_digest(summary)
            ):
                raise TaskExecutionUnknown("GitHub settlement is unconfirmed")
            self.tasks.store.append_batch([
                self._event(proposal.run_id, "github.completed", summary),
            ], expected_heads={
                **self._guard(proposal, claim_head), action.stream_id: effect_events[-1].event_hash,
            })
            return self.read_result(proposal.run_id)
        except BaseException as exc:
            try:
                self.tasks.store.append_batch([
                    self._event(proposal.run_id, "github.unknown", {
                        "run_id": proposal.run_id, "reason_code": "delivery_attempt_unconfirmed",
                        "evidence_digest": evidence_digest,
                    }),
                ], expected_heads={self.stream_id(proposal.run_id): claim_head})
            except Exception:
                pass
            if not isinstance(exc, Exception):
                raise
            raise TaskExecutionUnknown(
                "GitHub delivery is unconfirmed; observe remote state, never replay the attempt"
            ) from None

    def read_result(self, run_id: str) -> GitHubDeliveryResult:
        """Read verified historical evidence without any GitHub or Docker calls."""
        proposal, events = self._read(run_id)
        terminal = events[-1]
        if terminal.event_type == "github.denied":
            return GitHubDeliveryResult(run_id, "denied")
        if terminal.event_type not in {"github.completed", "github.unknown"}:
            raise TaskExecutionUnknown("delivery has no durable terminal result")
        evidence_digest = terminal.payload.get("evidence_digest")
        if terminal.event_type == "github.unknown" and dict(terminal.payload) != {
            "run_id": run_id, "reason_code": "delivery_attempt_unconfirmed",
            "evidence_digest": evidence_digest,
        }:
            raise TaskExecutionError("invalid delivery uncertainty record")
        if evidence_digest is None:
            if terminal.event_type != "github.unknown":
                raise TaskExecutionError("completed delivery lacks its evidence")
            return GitHubDeliveryResult(run_id, "unknown")
        evidence = self.results.load(run_id, expected_digest=evidence_digest)
        report = evidence.payload
        try:
            publication = self._publication(proposal, report["publication"])
            instant = datetime.fromisoformat(report["completed_at"])
            if utc_timestamp(instant) != report["completed_at"]:
                raise ValueError
            expected_report = self._report(proposal, publication, completed_at=report["completed_at"])
            if canonical_json(report) != canonical_json(expected_report):
                raise ValueError
        except (ValueError, TypeError, KeyError):
            raise TaskExecutionError("delivery evidence differs from its review") from None
        if terminal.event_type == "github.unknown":
            return GitHubDeliveryResult(run_id, "unknown", evidence.digest, publication.to_dict())
        summary = self._summary(proposal, publication.status, evidence.digest)
        if canonical_json(terminal.payload) != canonical_json(summary):
            raise TaskExecutionError("delivery outcome differs from its evidence")
        effect_events = self.tasks.store.verify_stream(proposal.action.stream_id)
        effect = _snapshot_from_events(effect_events, proposal.action.stream_id, proposal.run_id)
        expected = EffectStatus.SUCCEEDED if publication.status == "published" else EffectStatus.FAILED
        if (
            publication.status == "unknown" or effect is None or effect.status is not expected
            or effect.action_digest != proposal.action.action_digest
            or effect.result_digest != "sha256:" + content_digest(summary)
        ):
            raise TaskExecutionError("delivery evidence lacks its exact durable settlement")
        return GitHubDeliveryResult(run_id, publication.status, evidence.digest, publication.to_dict())

    def observe(self, run_id: str) -> GitHubObservation:
        """Record a read-only remote observation; never settle, replay, or repair.

        An absent ref/PR does not prove that an in-flight request cannot appear
        later. A matched PR records current provider state, not past causality.
        """
        proposal, events = self._read(run_id)
        if not any(event.event_type == "github.claimed" for event in events):
            raise TaskExecutionError("remote observation requires a previously claimed attempt")
        runner = self.connector
        if runner.digest != proposal.plan.connector_digest:
            raise DispatchDenied("observation connector differs from the reviewed repository policy")
        observation = runner.observe(proposal.plan)
        if not isinstance(observation, GitHubObservation):
            raise TypeError("GitHub observation must be typed host evidence")
        observation = GitHubObservation.from_dict(observation.to_dict())
        if (
            observation.run_id != run_id or observation.head_branch != proposal.plan.head_branch
            or observation.commit_sha != proposal.plan.commit_sha
            or observation.tree_sha != proposal.plan.tree_sha
            or (observation.pr_number is not None and observation.pr_url != (
                f"https://github.com/{proposal.plan.base.repository_full_name}/pull/{observation.pr_number}"
            ))
        ):
            raise TaskExecutionError("remote observation differs from its approved target")
        stream = self.observations_stream_id(run_id)
        previous = self.tasks.store.verify_stream(stream)
        self.tasks.store.append_batch([EventAppend(
            stream, "github.observed", self.tasks.actor_id, {
                "run_id": run_id, "action_digest": proposal.action.action_digest,
                "plan_digest": proposal.plan.digest, "observation": observation.to_dict(),
                "observed_at": utc_timestamp(self._clock()),
            },
        )], expected_heads={
            self.stream_id(run_id): events[-1].event_hash,
            stream: previous[-1].event_hash if previous else GENESIS_HASH,
        })
        return observation
