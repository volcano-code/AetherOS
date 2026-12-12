#!/usr/bin/env python3
"""Offline integration of fixed Hermes, authenticated decisions, Docker and local Git."""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.approvals.adapters import (  # noqa: E402
    GitHubApprovalAdapter, TestApprovalAdapter, WorkspaceApprovalAdapter,
)
from aetheros.approvals.credentials import ApprovalCredentials  # noqa: E402
from aetheros.approvals.service import ApprovalInbox  # noqa: E402
from aetheros.capabilities import DurableCapabilityRegistry  # noqa: E402
from aetheros.delivery import DeliveryArtifactStore  # noqa: E402
from aetheros.evaluation import TASKS, grade  # noqa: E402
from aetheros.harness import HarnessSpec  # noqa: E402
from aetheros.integrations.github import GitHubConnector, GitHubIssueClient  # noqa: E402
from aetheros.integrations.hermes.completion import MODEL, Provider  # noqa: E402
from aetheros.integrations.hermes.proposal_runtime import DockerProposalRuntime  # noqa: E402
from aetheros.integrations.hermes.source import verify_hermes_checkout  # noqa: E402
from aetheros.integrations.hermes.workspace_client import (  # noqa: E402
    WorkspaceWorkerClient, WorkspaceWorkerConfig,
)
from aetheros.ledger import SQLiteEventStore  # noqa: E402
from aetheros.ledger.models import canonical_json  # noqa: E402
from aetheros.security.approval import ApprovalRequest, decide  # noqa: E402
from aetheros.tasks import TaskExecutionError, TaskOrchestrator  # noqa: E402
from aetheros.tasks.github_delivery import GitHubDeliveryService  # noqa: E402
from aetheros.tasks.github_issue import GitHubIssueService  # noqa: E402
from aetheros.tasks.proposal_store import CandidateStore  # noqa: E402
from aetheros.tasks.repair import RepairWorkflow  # noqa: E402
from aetheros.tasks.test_execution import TestExecutionService  # noqa: E402
from aetheros.tasks.workspace import WorkspaceTaskService  # noqa: E402
from aetheros.tasks.workspace_recovery import WorkspaceReviewRecovery  # noqa: E402
from aetheros.tasks.workspace_review_store import WorkspaceReviewStore  # noqa: E402
from aetheros.testing.backend import DockerTestBackend, TestBackendResult  # noqa: E402
from aetheros.testing.evidence import TestEvidenceStore  # noqa: E402
from aetheros.testing.snapshot import SnapshotStore  # noqa: E402
from aetheros.workspaces.files import WorkspaceSpec  # noqa: E402
from scripts.aetheros_github_delivery_probe import (  # noqa: E402
    OWNER, _ObservedBackend, _ObservedWorker, _authenticated_receipt, require,
)
from scripts.aetheros_test_execution_probe import _assert_removed  # noqa: E402
from scripts.ci.github_fixture import GitHubFixture  # noqa: E402

HARNESS = HarnessSpec("repair", "Propose one complete replacement.", model_route="offline-fixture-v1")
HERMES = ROOT / "vendor" / "hermes"


def expiry():
    return datetime.now(timezone.utc) + timedelta(minutes=5)


def fixture_provider(case, reply_source, prior):
    async def complete(body):
        goal = json.loads(json.loads(body)["messages"][-1]["content"])
        inputs = goal["input"]
        require(inputs["source"] == case.before and case.dev_tests not in str(inputs)
                and "independent" not in str(inputs), "unexpected model material")
        if prior:
            repair = inputs["repair"]
            require(repair["previous_replacement"] == case.first
                    and repair["evidence_digest"] == prior["evidence_digest"]
                    and repair["feedback_codes"] == prior["feedback_codes"],
                    "repair was missing its original failure")
        else:
            require("repair" not in inputs, "unexpected feedback")
        reply = dict(goal["reply"], replacement=reply_source, explanation="Fix the reported case.")
        return canonical_json({
            "model": MODEL, "choices": [{"finish_reason": "stop", "message": {
                "role": "assistant", "content": canonical_json(reply),
            }}],
        }).encode()

    return Provider(complete)


def run_case(root, case, scenario, args, report):
    files = {case.path: case.before, "tests/__init__.py": "", "tests/test_contract.py": case.dev_tests}
    fixture = GitHubFixture(root / "git", files, repository_full_name=case.manifest()["repository"])
    fixture.issues[13].update(title="Fix " + case.slug, body=case.issue)
    peer = fixture.repository_full_name, fixture.repository_id, fixture
    connector = GitHubConnector(*peer)
    base = connector.read_base("main", tuple(files))
    runtime = DockerProposalRuntime(args.image_id)
    backend = DockerTestBackend(args.test_image_id)
    snapshots = SnapshotStore(root / "snapshots")
    reviews = WorkspaceReviewStore(root / "edit-reviews")
    evidence = TestEvidenceStore(root / "evidence")
    rounds = []
    report.update(scenario=scenario, base_commit=base.commit_sha, rounds=rounds)
    frozen = []

    def reopen(store):
        issues = GitHubIssueService(
            TaskOrchestrator(store), DeliveryArtifactStore(root / "issues"), GitHubIssueClient(*peer),
        )
        return RepairWorkflow(
            issues, CandidateStore(root / "private-candidates"), base, HARNESS, OWNER,
            "offline-" + case.slug, 13, case.slug, runtime.image_id,
        )

    for number, (variant, expected) in enumerate(scenario, 1):
        folder = root / f"round-{number}"
        for name, source in files.items():
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source, encoding="utf-8")
        workspace = WorkspaceSpec(folder, (case.path,), case.slug + "-" + str(number),
                                  read_only_paths=("tests/__init__.py", "tests/test_contract.py"))
        observed = _ObservedBackend(backend)
        with SQLiteEventStore(root / "events") as store:
            flow = reopen(store)
            tests = TestExecutionService(flow.issues.tasks, snapshots, evidence, observed,
                                         workspace=workspace, review_store=reviews)
            task_id = flow.begin(tests, repair=number == 2)
            reply = getattr(case, variant)
            provider = fixture_provider(case, reply, rounds[-1] if rounds else None)
            proposal = asyncio.run(flow.submit(runtime, provider)).report
            record = {"round": number, "task_id": task_id, "proposal": proposal, "approvals": {}}
            rounds.append(record)
            require(proposal["status"] == "accepted" and proposal["live_attempts"] == 0
                    and proposal["provider_attempts"] == 1 and proposal["runtime"]["cleanup_confirmed"],
                    "offline proposal failed")
        # Drop the task host and its ledger connection between settlement and review.
        with SQLiteEventStore(root / "events") as store:
            flow = reopen(store)
            tasks = flow.issues.tasks
            tests = TestExecutionService(tasks, snapshots, evidence, observed,
                                         workspace=workspace, review_store=reviews)
            require(flow.begin(tests, repair=number == 2) == task_id, "intake was replayed")
            worker = _ObservedWorker(WorkspaceWorkerClient(WorkspaceWorkerConfig(
                hermes_root=HERMES, python_executable=args.hermes_python.absolute(),
                workspace=workspace, timeout_seconds=30,
            )))
            capabilities = DurableCapabilityRegistry(
                store, DeliveryArtifactStore(root / "capabilities"), owner_id=OWNER,
            )
            digest = "sha256:" + workspace.manifest.digest
            capabilities.review(workspace.manifest, approval=decide(
                ApprovalRequest("scope-" + task_id, OWNER, digest), actor_id=OWNER,
                action_digest=digest, approve=True,
            ))
            capabilities.pin(worker.session_id, workspace.manifest)
            editor = WorkspaceTaskService(tasks, worker, capabilities, review_store=reviews)
            delivery = GitHubDeliveryService(
                tests, DeliveryArtifactStore(root / "plans"), DeliveryArtifactStore(root / "results"),
                connector, issue_service=flow.issues,
            )
            credentials = ApprovalCredentials(store, DeliveryArtifactStore(root / "credentials"))
            grant = credentials.issue(OWNER, ttl_seconds=600)
            inbox = ApprovalInbox(store, credentials, DeliveryArtifactStore(root / "inbox"), {
                "edit": WorkspaceApprovalAdapter(editor), "test": TestApprovalAdapter(tests),
                "github": GitHubApprovalAdapter(delivery),
            })

            def approve(key, ref, request, readback):
                return _authenticated_receipt(
                    inbox, grant, key, ref, request, readback,
                    lambda: (worker.calls, observed.calls, fixture.mutation_count), record["approvals"],
                )

            edit = flow.prepare_edit(editor, expires_at=expiry())
            require((folder / case.path).read_text() == case.before, "pre-approval write")
            editor.execute(edit, approve(
                "edit", task_id, edit, lambda: WorkspaceReviewRecovery(editor).restore(task_id).approval,
            ))
            test = tests.prepare(task_id, harness=HARNESS, expires_at=expiry())
            result = tests.execute(test, approve(
                "test", test.run_id, test, lambda: tests.decision(test.run_id),
            ))
            observed_result = TestBackendResult.from_dict(result.report["result"])
            _assert_removed(backend, observed_result)
            outcome = flow.settle(tests)
            terminal = store.verify_stream(flow.stream)[-1].payload
            record.update(
                run_id=test.run_id, snapshot=test.snapshot.digest, evidence_digest=result.evidence_digest,
                feedback_codes=list(terminal["feedback_codes"]), development=result.status,
                outcome=outcome, edits=worker.calls, tests=observed.calls,
                test_duration_ms=observed_result.duration_ms,
            )
            require(outcome == expected and worker.calls == observed.calls == 1,
                    "unexpected development result or duplicate dispatch")
            frozen.append(test.snapshot)
            if outcome == "passed":
                plan = delivery.prepare(
                    test.run_id, harness=HARNESS, base_branch="main", title="Fix " + case.slug,
                    body="Reviewed change with development test evidence.",
                    commit_message="fix: correct " + case.slug, author_name="AetherOS Fixture",
                    author_email="fixture@example.invalid", expires_at=expiry(),
                )
                decision = approve("github", plan.run_id, plan, lambda: delivery.decision(plan.run_id))
                require(fixture.mutation_count == 0, "approval triggered publication")
                publication = delivery.execute(plan, decision)
                require(publication.status == "published" and fixture.mutation_count == 5
                        and fixture.refs["main"] == base.commit_sha and len(fixture.pulls) == 1
                        and fixture.pulls[publication.publication["pr_number"]]["draft"]
                        and fixture.read_file(plan.plan.commit_sha, case.path) == reply,
                        "fixture delivery did not match the tested replacement")
                report["simulated_draft"] = plan.plan.commit_sha
            else:
                require(fixture.mutation_count == 0, "unexpected draft")
            report["summary"] = flow.summary()
            require(report["summary"]["provider_attempts"] == number
                    and report["summary"]["live_attempts"] == 0, "wrong request accounting")
            try:
                asyncio.run(flow.submit(runtime, provider))
            except TaskExecutionError:
                record["replay_denied"] = True
            else:
                raise RuntimeError("closed round accepted another call")

    # Nothing from this separate assessment is visible while a repair is possible.
    for snapshot, record in zip(frozen, rounds, strict=True):
        snapshots.validate(snapshot)
        source = (snapshot.root / case.path).read_text(encoding="utf-8")
        score = grade(case, source, backend)
        expected = "passed" if record["outcome"] == "passed" else "failed"
        require(score.status == expected and not score.feedback_codes
                and score.source_sha256 == next(f.sha256 for f in snapshot.files if f.path == case.path),
                "unexpected independent grade")
        record["independent"] = score.to_dict()
    report.update(status="passed", simulated_mutations=fixture.mutation_count,
                  proposal_requests=sum(r["proposal"]["provider_attempts"] for r in rounds),
                  per_round=flow.budget.descriptor())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image-id", required=True)
    parser.add_argument("--test-image-id", required=True)
    parser.add_argument("--hermes-python", type=Path, default=Path(sys.executable))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = {
        "version": 1, "status": "failed", "mode": "offline", "provider": "simulated",
        "approval": "authenticated_fixture", "issue": "synthetic", "github": "local_git_fixture",
        "live_gate": "not_run", "cases": {}, "hermes_commit": verify_hermes_checkout(HERMES),
        "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "dirty": bool(subprocess.check_output(
            ["git", "status", "--porcelain", "--", ".", ":(exclude)artifacts"], cwd=ROOT,
        )),
    }
    try:
        for slug, scenario in {
            "config": [("first", "repairable"), ("equivalent", "passed")],
            "pagination": [("reference", "passed")],
            "timezone": [("first", "repairable"), ("first", "exhausted")],
        }.items():
            details = report["cases"][slug] = {}
            with tempfile.TemporaryDirectory(prefix="aetheros-repair-") as temp:
                run_case(Path(temp), TASKS[slug], scenario, args, details)
            print(slug, [record["outcome"] for record in details["rounds"]], flush=True)
        report["status"] = "passed"
    finally:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as output:
            json.dump(report, output, indent=2)
            output.write("\n")


if __name__ == "__main__":
    main()
