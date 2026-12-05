#!/usr/bin/env python3
"""One explicitly reviewed cloud acceptance: Issue -> Hermes -> Docker -> draft PR.

This is a narrow trusted-host adapter, not a model tool or an unattended queue.
It accepts only a newly created, owner-pushed launch branch for the fixed public
repository and bug. No write is retried; UNKNOWN remains UNKNOWN after reads.
Only closed status fields, identities and digests enter the public report.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.capabilities import CapabilityRegistry  # noqa: E402
from aetheros.delivery import DeliveryArtifactStore  # noqa: E402
from aetheros.effects import EffectCoordinator, EffectStatus  # noqa: E402
from aetheros.harness import HarnessSpec  # noqa: E402
from aetheros.integrations.github import GitHubConnector, GitHubHTTPTransport  # noqa: E402
from aetheros.integrations.github.issues import GitHubIssueClient  # noqa: E402
from aetheros.integrations.hermes.source import verify_hermes_checkout  # noqa: E402
from aetheros.integrations.hermes.workspace_client import (  # noqa: E402
    WorkspaceWorkerClient, WorkspaceWorkerConfig,
)
from aetheros.ledger import SQLiteEventStore  # noqa: E402
from aetheros.ledger.models import canonical_json  # noqa: E402
from aetheros.security.approval import ApprovalRequest, decide  # noqa: E402
from aetheros.tasks import TaskExecutionUnknown, TaskOrchestrator, TaskState  # noqa: E402
from aetheros.tasks.github_delivery import GitHubDeliveryService  # noqa: E402
from aetheros.tasks.github_issue import GitHubIssueService  # noqa: E402
from aetheros.tasks.test_execution import TestExecutionService  # noqa: E402
from aetheros.tasks.workspace import WorkspaceTaskService  # noqa: E402
from aetheros.tasks.workspace_review_store import WorkspaceReviewStore  # noqa: E402
from aetheros.testing.backend import DockerTestBackend, TestBackendResult  # noqa: E402
from aetheros.testing.evidence import TestEvidenceStore  # noqa: E402
from aetheros.testing.snapshot import SnapshotStore  # noqa: E402
from aetheros.workspaces.files import WorkspaceSpec  # noqa: E402
from scripts.aetheros_test_execution_probe import _assert_removed  # noqa: E402

REPOSITORY = "volcano-code/AetherOS"
REPOSITORY_ID = 1462425511
ACTOR_ID = 218069880
ISSUE_NUMBER = 13
OWNER = "github-user:218069880"
GOAL = "Reject non-string Harness policy keys without losing reviewed data"
SOURCE_PATH = "aetheros/harness/schema.py"
SOURCE_BEFORE_SHA256 = "6525c08cd3301e6ed9961cef3128cb2a8eed40f6eeabdb6a3da31beecce3e2e5"
SELECTED_PATHS = (
    "aetheros/__init__.py", "aetheros/harness/__init__.py", SOURCE_PATH,
    "tests/__init__.py", "tests/test_harness_policy_keys.py",
)
WORKFLOW_PATH = ".github/workflows/github-live-acceptance.yml"
HARNESS = HarnessSpec("phase141-github-live-acceptance", GOAL)
_FIELDS = {
    "version", "acceptance_id", "repository_full_name", "repository_id", "actor_id",
    "base_branch", "base_sha", "issue_number", "issue_digest", "source_path",
    "source_before_sha256", "replacement", "replacement_sha256", "selected_files",
    "title", "body", "commit_message", "author_name", "author_email",
}
_HEX40 = re.compile(r"[0-9a-f]{40}\Z")
_HEX64 = re.compile(r"[0-9a-f]{64}\Z")


class AcceptancePolicyError(RuntimeError):
    """A fixed, non-sensitive diagnostic code."""


def require(condition, code):
    if not condition:
        raise AcceptancePolicyError(code)


def sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def strict_json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, "duplicate_json_key")
            result[key] = value
        return result

    def invalid(_):
        raise AcceptancePolicyError("nonfinite_json_number")

    try:
        return json.loads(raw, object_pairs_hook=pairs, parse_constant=invalid)
    except (ValueError, UnicodeError, RecursionError):
        raise AcceptancePolicyError("invalid_json") from None


def read_json(path, *, maximum=128 * 1024):
    """Bounded regular-file read; never follow a request-file symlink."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as handle:
        metadata = os.fstat(handle.fileno())
        require(stat.S_ISREG(metadata.st_mode), "json_file_not_regular")
        require(metadata.st_size <= maximum, "json_file_too_large")
        raw = handle.read(maximum + 1)
        require(len(raw) <= maximum, "json_file_too_large")
    return strict_json(raw)


def _text(value, maximum, *, multiline=False):
    if type(value) is not str or not 1 <= len(value.encode("utf-8")) <= maximum:
        return False
    if not multiline and value != value.strip():
        return False
    return not any(
        ord(char) == 127 or ord(char) < 32 and char not in ("\n\t" if multiline else "")
        for char in value
    )


@dataclass(frozen=True, slots=True)
class LiveAcceptanceRequest:
    acceptance_id: str
    base_branch: str
    base_sha: str
    issue_digest: str
    replacement: str = field(repr=False)
    replacement_sha256: str
    selected_files: tuple[tuple[str, str], ...]
    title: str = field(repr=False)
    body: str = field(repr=False)
    commit_message: str = field(repr=False)
    author_name: str
    author_email: str

    @classmethod
    def from_dict(cls, value):
        try:
            require(type(value) is dict and set(value) == _FIELDS, "manifest_fields")
            require(type(value["version"]) is int and value["version"] == 1, "manifest_version")
            require(value["repository_full_name"] == REPOSITORY
                    and type(value["repository_id"]) is int
                    and value["repository_id"] == REPOSITORY_ID, "manifest_repository")
            require(type(value["actor_id"]) is int and value["actor_id"] == ACTOR_ID,
                    "manifest_actor")
            require(type(value["issue_number"]) is int and value["issue_number"] == ISSUE_NUMBER,
                    "manifest_issue")
            identity = value["acceptance_id"]
            require(type(identity) is str and str(UUID(identity)) == identity, "manifest_uuid")
            require(value["base_branch"] == "acceptance/phase141-baseline-" + identity,
                    "manifest_base_branch")
            require(type(value["base_sha"]) is str and _HEX40.fullmatch(value["base_sha"]),
                    "manifest_base_sha")
            for name in ("issue_digest", "source_before_sha256", "replacement_sha256"):
                require(type(value[name]) is str and _HEX64.fullmatch(value[name]),
                        "manifest_digest")
            require(value["source_path"] == SOURCE_PATH
                    and value["source_before_sha256"] == SOURCE_BEFORE_SHA256,
                    "manifest_source")
            require(_text(value["replacement"], 16 * 1024, multiline=True), "manifest_replacement")
            require(sha256(value["replacement"]) == value["replacement_sha256"]
                    and value["replacement_sha256"] != SOURCE_BEFORE_SHA256,
                    "manifest_replacement_digest")
            selected = value["selected_files"]
            require(type(selected) is list and len(selected) == len(SELECTED_PATHS),
                    "manifest_selected_files")
            for item in selected:
                require(type(item) is dict and set(item) == {"path", "sha256"}
                        and type(item["sha256"]) is str and _HEX64.fullmatch(item["sha256"]),
                        "manifest_selected_files")
            require(tuple(item["path"] for item in selected) == SELECTED_PATHS,
                    "manifest_selected_paths")
            selected_files = tuple((item["path"], item["sha256"]) for item in selected)
            require(dict(selected_files)[SOURCE_PATH] == SOURCE_BEFORE_SHA256,
                    "manifest_selected_source")
            require(dict(selected_files)["tests/__init__.py"] == sha256(""),
                    "manifest_test_package")
            for name, limit, multiline in (
                ("title", 256, False), ("body", 16 * 1024, True),
                ("commit_message", 4096, True), ("author_name", 100, False),
                ("author_email", 254, False),
            ):
                require(_text(value[name], limit, multiline=multiline), "manifest_publication_text")
            require(value["author_name"] == "AetherOS Acceptance"
                    and value["author_email"] == "aetheros-acceptance@users.noreply.github.com",
                    "manifest_author")
            return cls(identity, value["base_branch"], value["base_sha"], value["issue_digest"],
                       value["replacement"], value["replacement_sha256"], selected_files,
                       value["title"], value["body"], value["commit_message"],
                       value["author_name"], value["author_email"])
        except (ValueError, TypeError, KeyError, AttributeError, UnicodeError):
            raise AcceptancePolicyError("invalid_manifest") from None

    def to_dict(self):
        return {
            "version": 1, "acceptance_id": self.acceptance_id,
            "repository_full_name": REPOSITORY, "repository_id": REPOSITORY_ID,
            "actor_id": ACTOR_ID, "base_branch": self.base_branch, "base_sha": self.base_sha,
            "issue_number": ISSUE_NUMBER, "issue_digest": self.issue_digest,
            "source_path": SOURCE_PATH, "source_before_sha256": SOURCE_BEFORE_SHA256,
            "replacement": self.replacement, "replacement_sha256": self.replacement_sha256,
            "selected_files": [{"path": path, "sha256": digest}
                               for path, digest in self.selected_files],
            "title": self.title, "body": self.body, "commit_message": self.commit_message,
            "author_name": self.author_name, "author_email": self.author_email,
        }

    @property
    def digest(self):
        return sha256(canonical_json(self.to_dict()))


def validate_event(request, event, environment):
    """Check actual Actions event data, independently of the YAML condition."""
    ref = "refs/heads/acceptance/phase141-live-" + request.acceptance_id
    require(isinstance(event, Mapping), "event_shape")
    repository = event.get("repository", {})
    sender = event.get("sender", {})
    require(isinstance(repository, Mapping) and isinstance(sender, Mapping), "event_shape")
    require(event.get("created") is True and event.get("deleted") is False
            and event.get("before") == "0" * 40, "event_not_new_branch")
    require(type(repository.get("id")) is int and repository["id"] == REPOSITORY_ID
            and repository.get("full_name") == REPOSITORY, "event_repository")
    require(type(sender.get("id")) is int and sender["id"] == ACTOR_ID, "event_actor")
    require(event.get("ref") == ref, "event_ref")
    after = event.get("after")
    require(type(after) is str and _HEX40.fullmatch(after) and after != "0" * 40, "event_sha")
    expected = {
        "GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "push", "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_REPOSITORY": REPOSITORY, "GITHUB_REPOSITORY_ID": str(REPOSITORY_ID),
        "GITHUB_ACTOR_ID": str(ACTOR_ID), "GITHUB_REF": ref, "GITHUB_SHA": after,
        "GITHUB_SERVER_URL": "https://github.com", "GITHUB_API_URL": "https://api.github.com",
        "GITHUB_WORKFLOW_REF": REPOSITORY + "/" + WORKFLOW_PATH + "@" + ref,
        "GITHUB_WORKFLOW_SHA": after,
    }
    require(all(environment.get(key) == value for key, value in expected.items()),
            "actions_context_mismatch")
    run_id = environment.get("GITHUB_RUN_ID", "")
    require(type(run_id) is str and re.fullmatch(r"[1-9][0-9]{0,19}", run_id), "actions_run_id")
    return {"run_id": run_id, "run_attempt": 1, "ref": ref, "sha": after,
            "url": f"https://github.com/{REPOSITORY}/actions/runs/{run_id}"}


def validate_remote_base(request, base):
    require(base.repository_full_name == REPOSITORY and base.repository_id == REPOSITORY_ID
            and base.base_branch == request.base_branch and base.commit_sha == request.base_sha,
            "remote_base_mismatch")
    require(tuple((item.path, item.sha256) for item in base.files) == request.selected_files,
            "remote_files_mismatch")
    require(all(item.mode == "100644" and len(item.content.encode("utf-8")) <= 16 * 1024
                for item in base.files), "remote_files_policy")


def validate_issue(request, issue):
    require(issue.repository_full_name == REPOSITORY and issue.repository_id == REPOSITORY_ID
            and issue.number == ISSUE_NUMBER and issue.state == "open"
            and issue.digest == request.issue_digest, "remote_issue_mismatch")


class ObservedTransport:
    """Record transport outcomes without response bodies, payloads or credentials."""

    def __init__(self, delegate, *, changed=lambda: None):
        self.delegate = delegate
        self.requests = []
        self.before_mutation = None
        self.changed = changed

    @property
    def descriptor(self):
        return self.delegate.descriptor

    @property
    def mutation_count(self):
        return sum(item["method"] == "POST" for item in self.requests)

    def request(self, method, path, payload=None):
        prefix = "/repos/" + REPOSITORY
        require(type(path) is str and (path == prefix or path.startswith(prefix + "/")),
                "transport_repository")
        suffix = path[len(prefix):].split("?", 1)[0]
        writes = {"/git/blobs": "blob", "/git/trees": "tree", "/git/commits": "commit",
                  "/git/refs": "branch", "/pulls": "pull_request"}
        if method == "POST":
            require(suffix in writes and "?" not in path, "transport_write_path")
            require(self.before_mutation is not None, "transport_write_before_review")
            stage = writes[suffix]
            require(self.mutation_count < 5
                    and stage == tuple(writes.values())[self.mutation_count],
                    "transport_write_replay_or_order")
            # Permit consumption and the step marker must exist before any bytes leave.
            self.before_mutation(stage)
        else:
            require(method == "GET" and payload is None, "transport_read_method")
            stage = "issue_read" if suffix == "/issues/13" else "repository_read"
        require(len(self.requests) < 512, "transport_request_limit")
        record = {"method": method, "stage": stage, "status": None, "transport_error": False}
        self.requests.append(record)
        self.changed()
        try:
            response = self.delegate.request(method, path, payload)
        except Exception:
            record["transport_error"] = True
            self.changed()
            raise
        if type(response.status) is int and 100 <= response.status <= 599:
            record["status"] = response.status
        self.changed()
        return response


def write_report(path, report):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def runtime_provenance(value):
    fields = {"base_tag_for_ci_sampling", "base_repo_digest", "base_image_id", "image_id",
              "architecture", "os", "source_recipe", "source_recipe_sha256",
              "cross_run_image_pin_claimed"}
    require(type(value) is dict and set(value) == fields, "runtime_provenance_fields")
    require(value["base_tag_for_ci_sampling"] == "python:3.13-slim-bookworm"
            and value["source_recipe"] == "scripts/ci/test-runtime.Dockerfile"
            and value["cross_run_image_pin_claimed"] is False
            and value["os"] == "linux" and value["architecture"] in {"amd64", "arm64"},
            "runtime_provenance_policy")
    for key in ("base_image_id", "image_id"):
        require(type(value[key]) is str and re.fullmatch(r"sha256:[0-9a-f]{64}", value[key]),
                "runtime_image_digest")
    require(type(value["base_repo_digest"]) is str
            and re.fullmatch(r"(?:docker.io/library/)?python@sha256:[0-9a-f]{64}",
                             value["base_repo_digest"]), "runtime_base_digest")
    require(value["source_recipe_sha256"] == hashlib.sha256(
        (ROOT / "scripts/ci/test-runtime.Dockerfile").read_bytes()).hexdigest(),
        "runtime_recipe_digest")
    return dict(value)


def _receipt(proposal):
    return decide(proposal.approval_request, actor_id=OWNER,
                  action_digest=proposal.action.action_digest, approve=True)


def _backend_summary(result):
    return {"run_id": result.run_id, "status": result.status, "exit_code": result.exit_code,
            "container_id": result.container_id, "image_id": result.image_id,
            "backend_digest": result.backend_digest,
            "termination_confirmed": result.termination_confirmed,
            "cleanup_confirmed": result.cleanup_confirmed, "reason_code": result.reason_code,
            "stdout_sha256": sha256(result.stdout), "stderr_sha256": sha256(result.stderr)}


def execute_acceptance(request, provenance, transport, report, persist):
    """The only call path that can reach production GitHub mutations."""
    require(sys.version_info[:2] == (3, 14), "host_python_must_be_314")
    hermes_root = ROOT / "vendor/hermes"
    report["hermes_commit"] = verify_hermes_checkout(hermes_root)
    backend = DockerTestBackend(provenance["image_id"])
    report["runtime_provenance"] = provenance
    report["backend_digest"] = backend.digest
    connector = GitHubConnector(REPOSITORY, REPOSITORY_ID, transport)
    issue_client = GitHubIssueClient(REPOSITORY, REPOSITORY_ID, transport)
    report["phase"] = "read_base_and_issue"
    base = connector.read_base(request.base_branch, SELECTED_PATHS)
    validate_remote_base(request, base)
    validate_issue(request, issue_client.read(ISSUE_NUMBER))
    report["base_tree_sha"] = base.tree_sha
    persist()
    with tempfile.TemporaryDirectory(prefix="aetheros-live-private-") as temporary:
        private = Path(temporary)
        workspace_root = private / "workspace"
        for item in base.files:
            target = workspace_root / item.path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(item.content, encoding="utf-8")
        workspace = WorkspaceSpec(workspace_root, SELECTED_PATHS, "phase141-live-acceptance")
        snapshots = SnapshotStore(private / "snapshots")
        report["phase"] = "baseline_regression"
        before = snapshots.capture(workspace, run_id=str(uuid4()),
                                   expected_revision=snapshots.revision_for(workspace))
        before_result = backend.run(run_id=before.run_id, snapshot_root=before.root)
        report["baseline_regression"] = _backend_summary(before_result)
        report["baseline_regression"]["snapshot_digest"] = before.digest
        persist()
        _assert_removed(backend, before_result)
        require(before_result.status == "failed" and before_result.exit_code == 1
                and "Ran 8 tests" in before_result.stderr
                and "FAIL: test_rejects_colliding_keys_in_either_insertion_order" in before_result.stderr
                and "FAILED (failures=" in before_result.stderr
                and "ERROR:" not in before_result.stderr, "baseline_did_not_reproduce_bug")
        edit_reviews = WorkspaceReviewStore(private / "edit-reviews")
        client = WorkspaceWorkerClient(WorkspaceWorkerConfig(
            hermes_root=hermes_root, python_executable=Path(sys.executable),
            workspace=workspace, timeout_seconds=30,
        ))
        capabilities = CapabilityRegistry()
        capability = workspace.manifest
        capability_digest = "sha256:" + capability.digest
        capabilities.review(capability, approval=decide(
            ApprovalRequest("live-acceptance-capability", OWNER, capability_digest),
            actor_id=OWNER, action_digest=capability_digest, approve=True,
        ))
        capabilities.pin(client.session_id, capability)
        with SQLiteEventStore(private / "ledger.sqlite") as store:
            tasks = TaskOrchestrator(store)
            issues = GitHubIssueService(tasks, DeliveryArtifactStore(private / "issues"), issue_client)
            binding = issues.create_task(ISSUE_NUMBER, user_id=OWNER, goal=GOAL, harness=HARNESS)
            validate_issue(request, binding.issue)
            require(binding.user_id == OWNER and binding.harness_digest == HARNESS.digest
                    and binding.goal_digest == sha256(canonical_json(GOAL))
                    and binding.client_digest == issue_client.digest,
                    "issue_binding_owner")
            report["issue"] = {"number": ISSUE_NUMBER, "id": binding.issue.issue_id,
                               "url": binding.issue.url, "digest": binding.issue.digest,
                               "binding_digest": binding.digest, "ledger_head": binding.ledger_head}
            report["task_id"] = binding.task_id
            edits = WorkspaceTaskService(tasks, client, capabilities, review_store=edit_reviews)
            report["phase"] = "hermes_edit"
            persist()
            edit = edits.prepare(binding.task_id, harness=HARNESS, path=SOURCE_PATH,
                                 replacement=request.replacement,
                                 expires_at=datetime.now(timezone.utc) + timedelta(minutes=5))
            edited = edits.execute(edit, _receipt(edit))
            require(edited.task.state is TaskState.COMPLETED, "hermes_edit_not_completed")
            require(hashlib.sha256((workspace_root / SOURCE_PATH).read_bytes()).hexdigest()
                    == request.replacement_sha256, "hermes_edit_content_mismatch")
            report["edit"] = {"action_digest": edit.action.action_digest,
                              "effect_id": edit.action.effect_id, "status": "completed"}
            tests = TestExecutionService(tasks, snapshots, TestEvidenceStore(private / "test-evidence"),
                                         backend, workspace=workspace, review_store=edit_reviews)
            test = tests.prepare(binding.task_id, harness=HARNESS,
                                 expires_at=datetime.now(timezone.utc) + timedelta(minutes=5))
            report["phase"] = "approved_docker_tests"
            persist()
            tested = tests.execute(test, _receipt(test))
            require(tested.report is not None, "test_report_missing")
            after_result = TestBackendResult.from_dict(tested.report["result"])
            report["tests"] = {**_backend_summary(after_result),
                               "action_digest": test.action.action_digest,
                               "evidence_digest": tested.evidence_digest,
                               "snapshot_digest": test.snapshot.digest,
                               "revision": test.snapshot.revision}
            persist()
            _assert_removed(backend, after_result)
            require(tested.status == "passed" and after_result.status == "passed"
                    and "Ran 8 tests" in after_result.stderr, "approved_regressions_not_passed")
            service = GitHubDeliveryService(
                tests, DeliveryArtifactStore(private / "delivery-reviews"),
                DeliveryArtifactStore(private / "delivery-results"), connector, issue_service=issues,
            )
            report["phase"] = "prepare_delivery"
            proposal = service.prepare(
                test.run_id, harness=HARNESS, base_branch=request.base_branch,
                title=request.title, body=request.body, commit_message=request.commit_message,
                author_name=request.author_name, author_email=request.author_email,
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
            )
            validate_remote_base(request, proposal.plan.base)
            require(proposal.plan.path == SOURCE_PATH
                    and sha256(proposal.plan.replacement) == request.replacement_sha256,
                    "delivery_plan_changed")
            require(proposal.action.arguments["source"]["issue"]["issue_digest"]
                    == request.issue_digest, "delivery_issue_changed")
            service.record_decision(proposal, _receipt(proposal))
            restored = service.restore(proposal.run_id)
            require(restored.action.action_digest == proposal.action.action_digest
                    and restored.plan.digest == proposal.plan.digest and transport.mutation_count == 0,
                    "review_restore_changed_or_wrote")
            source_streams = [tasks.stream_id(binding.task_id), binding.stream_id,
                              edit.action.stream_id, tests.stream_id(test.run_id), test.action.stream_id]
            source_heads = {stream: store.verify_stream(stream)[-1].event_hash
                            for stream in source_streams}
            report["delivery"] = {
                "run_id": proposal.run_id, "action_digest": proposal.action.action_digest,
                "plan_digest": proposal.plan.digest, "review_digest": proposal.review_digest,
                "base_commit_sha": proposal.plan.base.commit_sha,
                "blob_sha": proposal.plan.blob_sha, "tree_sha": proposal.plan.tree_sha,
                "commit_sha": proposal.plan.commit_sha, "head_branch": proposal.plan.head_branch,
                "title_sha256": sha256(proposal.plan.title), "body_sha256": sha256(proposal.plan.body),
                "commit_message_sha256": sha256(proposal.plan.commit_message),
                "status": "approved_not_dispatched",
            }
            report["phase"] = "publish_once"
            report["status"] = "unknown"
            persist()  # Complete review identity is available even if the process dies on a write.

            def require_consumed(stage):
                effect = EffectCoordinator(store).get(proposal.action.stream_id, proposal.run_id)
                require(effect is not None and effect.status is EffectStatus.DISPATCH_STARTED,
                        "write_preceded_permit_consumption")
                events = store.verify_stream(service.steps_stream_id(proposal.run_id))
                require(events and events[-1].payload["phase"] == "before"
                        and events[-1].payload["stage"] == stage, "write_preceded_step_marker")
                require(transport.mutation_count < 5, "mutation_limit")

            transport.before_mutation = require_consumed
            try:
                service.execute(restored, service.decision(proposal.run_id))
            except TaskExecutionUnknown:
                pass  # Persisted uncertainty is read once; there is deliberately no retry path.
            finally:
                transport.before_mutation = None
            result = service.read_result(proposal.run_id)
            report["delivery"].update(result.to_dict())
            steps = store.verify_stream(service.steps_stream_id(proposal.run_id))
            report["delivery"]["progress_events"] = len(steps)
            report["delivery"]["progress_head"] = steps[-1].event_hash if steps else None
            report["delivery"]["last_stage"] = steps[-1].payload["stage"] if steps else None
            report["delivery"]["last_phase"] = steps[-1].payload["phase"] if steps else None
            effect = EffectCoordinator(store).get(proposal.action.stream_id, proposal.run_id)
            report["delivery"]["effect_status"] = effect.status.value if effect else None
            report["phase"] = "read_only_observation"
            persist()
            writes_before_observation = transport.mutation_count
            report["observation"] = service.observe(proposal.run_id).to_dict()
            require(transport.mutation_count == writes_before_observation, "observation_wrote")
            report["delivery"]["status_after_observation"] = service.read_result(proposal.run_id).status
            require(report["delivery"]["status_after_observation"] == result.status,
                    "observation_changed_settlement")
            require(all(store.verify_stream(stream)[-1].event_hash == digest
                        for stream, digest in source_heads.items()), "source_history_changed")
            report["source_histories_preserved"] = True
            report["phase"] = "completed"
            report["status"] = (
                "passed" if result.status == "published" and report["observation"]["status"] == "matched"
                and len(steps) == 10 and transport.mutation_count == 5
                and all(item["status"] == 201 for item in transport.requests if item["method"] == "POST")
                else "unknown" if result.status == "unknown" else "failed"
            )
            persist()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument("--runtime-provenance", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/live-acceptance/report.json")
    arguments = parser.parse_args(argv)
    report = {
        "version": 1, "status": "blocked", "phase": "admission", "repository": REPOSITORY,
        "repository_id": REPOSITORY_ID, "actor_id": ACTOR_ID, "issue_number": ISSUE_NUMBER,
        "python_version": sys.version.split()[0], "github_provider_simulated": False,
        "llm_generated_proposal": False, "automatic_write_retries": 0,
        "approval_authority": "fixed owner manifest and independent trusted-host decisions",
        "global_exactly_once_claimed": False, "private_ledger_uploaded": False,
        "real_github_write_attempts": 0, "http": [],
    }
    transport = None

    def persist():
        if transport is not None:
            report["http"] = transport.requests
            report["real_github_write_attempts"] = transport.mutation_count
            report["pull_request_http_status"] = next(
                (item["status"] for item in transport.requests if item["stage"] == "pull_request"), None,
            )
        write_report(arguments.output, report)

    try:
        request = LiveAcceptanceRequest.from_dict(read_json(ROOT / "acceptance/live-request.json"))
        event_path = os.environ.get("GITHUB_EVENT_PATH")
        require(bool(event_path), "actions_event_missing")
        context = validate_event(request, read_json(event_path, maximum=2 * 1024 * 1024), os.environ)
        report.update({"acceptance_id": request.acceptance_id, "manifest_digest": request.digest,
                       "actions": context, "base_branch": request.base_branch,
                       "base_sha": request.base_sha, "issue_digest": request.issue_digest,
                       "source_before_sha256": SOURCE_BEFORE_SHA256,
                       "replacement_sha256": request.replacement_sha256,
                       "selected_files": [{"path": path, "sha256": digest}
                                          for path, digest in request.selected_files],
                       "harness_digest": HARNESS.digest, "status": "admitted"})
        persist()
        if arguments.validate_only:
            return 0
        require(arguments.runtime_provenance is not None, "runtime_provenance_missing")
        provenance = runtime_provenance(read_json(arguments.runtime_provenance))
        token = os.environ.pop("AETHEROS_LIVE_TOKEN", None)
        require(bool(token), "explicit_live_token_missing")
        transport = ObservedTransport(GitHubHTTPTransport(token), changed=persist)
        execute_acceptance(request, provenance, transport, report, persist)
    except Exception as error:
        report["status"] = "unknown" if transport and transport.mutation_count else "blocked"
        report["error"] = {"type": type(error).__name__,
                           "code": str(error) if isinstance(error, AcceptancePolicyError)
                           else "acceptance_execution_failed"}
        persist()
    # No traceback, raw tool output, token, source, Issue text or provider error body is printed.
    # The same public summary is also available to read-only log consumers that
    # cannot download ZIP artifacts. The prefix identifies this one final record.
    print("AETHEROS_LIVE_ACCEPTANCE_REPORT=" + json.dumps(report, sort_keys=True))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
