#!/usr/bin/env python3
"""Run offline recovery contracts and replay the published development batch.

Run from a clean checkout and redirect stdout outside it. No Docker, submodule
initialization, model, credentials or holdout material are needed.
"""

from __future__ import annotations

import argparse
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from aetheros.evaluation.batch import replay  # noqa: E402
from aetheros.integrations.hermes.source import EXPECTED_HERMES_SHA  # noqa: E402
from aetheros.integrations.hermes.workspace_client import parse_protocol_json  # noqa: E402
from scripts.aetheros_eval_split import check_public  # noqa: E402

PUBLIC = ROOT / "docs/evidence/phase1-8/development-batch.json"
CASES = (
    "test_workbench_api.WorkbenchTests.test_concurrent_submission_replays_the_same_result_under_a_fresh_connection",
    "test_approval_service.ApprovalInboxTests.test_same_decision_returns_the_original_receipt_without_new_events",
    "test_approval_service.ApprovalInboxTests.test_competing_approve_and_deny_commit_exactly_one_original_and_one_receipt",
    "test_approval_service.ApprovalInboxTests.test_owner_is_checked_before_private_artifact_load",
    "test_workbench_api.WorkbenchTests.test_revocation_during_projection_withholds_workflow_responses",
    "test_workbench_worker.WorkerTests.test_competing_process_cannot_steal_inflight_test",
    "test_workbench_worker.WorkerTests.test_revoked_edit_after_approval_blocks_with_only_the_original_intent",
    "test_workbench_worker.WorkerTests.test_expired_dispatch_after_approval_does_not_stop_the_worker",
    "test_workbench_worker.WorkerTests.test_restart_between_each_domain_commit_and_queue_ack_never_repeats",
    "test_workbench_worker.WorkerTests.test_restart_after_test_settlement_releases_only_one_repair",
    "test_workbench_worker.WorkerTests.test_cancel_during_test_preserves_its_settlement_and_skips_delivery",
    "test_workbench_worker.WorkerTests.test_cleanup_unconfirmed_stays_unknown_across_restart",
    "test_workbench_worker.WorkerTests.test_lost_draft_ack_is_never_replayed_or_reported_as_published",
    "test_workbench_trace.TraceTests.test_only_owner_can_read_finished_workflows_and_export_has_no_raw_identifiers",
    "test_workbench_trace.TraceTests.test_two_attempts_link_verified_receipts_to_real_permits_across_restart",
    "test_workbench_trace.TraceTests.test_damaged_receipt_fails_closed_without_partial_export",
    "test_workbench_trace.TraceTests.test_missing_authenticated_decision_cannot_turn_denial_into_no_decision",
    "test_workbench_trace.TraceTests.test_missing_effect_suffix_cannot_erase_a_completed_dispatch",
    "test_test_execution.TestExecutionWorkflowTests.test_changed_source_before_preparation_is_rejected",
    "test_issue_linked_delivery.IssueLinkedDeliveryTests.test_issue_close_or_revision_change_before_claim_has_zero_writes",
    "test_github_delivery.GitHubDeliveryWorkflowTests.test_lost_ack_at_each_mutation_is_nonreplayable_unknown",
    "test_github_delivery.GitHubDeliveryWorkflowTests.test_lost_pr_ack_observation_matches_without_changing_original_unknown",
)


def source():
    """Bind the control checkout and its gitlink, without importing upstream code."""
    def git(*args):
        return subprocess.check_output(
            ["git", "-c", "core.fsmonitor=false", *args], cwd=ROOT,
            env={"PATH": os.defpath, "GIT_CONFIG_NOSYSTEM": "1",
                 "GIT_CONFIG_GLOBAL": os.devnull, "GIT_OPTIONAL_LOCKS": "0"},
            text=True, timeout=15, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ).strip()

    commit = git("rev-parse", "--verify", "HEAD")
    pin = re.fullmatch(r"160000 commit ([0-9a-f]{40})\tvendor/hermes",
                       git("ls-tree", commit, "--", "vendor/hermes"))
    if not re.fullmatch(r"[0-9a-f]{40}", commit) or not pin:
        raise ValueError("missing source identity")
    dirty = git("status", "--porcelain", "--ignore-submodules=none", "--untracked-files=normal")
    return {"commit": commit, "dirty": bool(dirty), "hermes_gitlink": pin[1]}


def identify():
    try:
        return source()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def run_case(name):
    """Require the exact test to run once. Never export diagnostics from a test."""
    try:
        suite = unittest.TestLoader().loadTestsFromName(name)
        if suite.countTestCases() != 1 or next(iter(suite)).id() != name:
            return "missing"
        result = unittest.TestResult()
        suite.run(result)
        if not result.wasSuccessful() or result.expectedFailures:
            return "failed"
        if result.skipped:
            return "skipped"
        return "passed" if result.testsRun == 1 else "missing"
    except (Exception, SystemExit):
        return "failed"


def verify_batch():
    try:
        with PUBLIC.open("rb") as stream:
            raw = stream.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError
        record = parse_protocol_json(raw)
        stats = replay(record)
        context = record["context"]
        if (record["status"] != "passed" or context["dirty"]
                or context["manifest_sha256"] != check_public()["development_manifest_sha256"]):
            raise ValueError
        return {"status": "passed", "sha256": sha256(raw).hexdigest(), "commit": context["commit"],
                **{k: stats[k] for k in ("started", "first_passed", "final_passed", "development_misses")}}
    except Exception:
        return {"status": "failed"}


def _retrieval():
    # Keep v1 independent of the retrieval implementation and its data files.
    try:
        from scripts.verify_retrieval_evidence import EVIDENCE, verify_retrieval
        return verify_retrieval(EVIDENCE)
    except (Exception, SystemExit):
        return {"status": "failed"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--include-retrieval", action="store_true",
                        help="also verify and replay the frozen Phase 1.10 artifacts (report v2)")
    args = parser.parse_args(argv)
    # Child processes inherit file descriptors, not Python's stream redirects.
    with ExitStack() as stack:
        sink = stack.enter_context(open(os.devnull, "w"))
        stack.enter_context(redirect_stdout(sink))
        stack.enter_context(redirect_stderr(sink))
        for fd in (1, 2):
            saved = os.dup(fd)
            stack.callback(os.close, saved)
            stack.callback(os.dup2, saved, fd)
            os.dup2(sink.fileno(), fd)
        before = identify()
        checks = [{"id": name, "status": run_case(name)} for name in CASES]
        batch = verify_batch()
        if args.include_retrieval:
            retrieval = _retrieval()
        after = identify()
    stable = before is not None and before == after
    passed = (stable and not before["dirty"] and before["hermes_gitlink"] == EXPECTED_HERMES_SHA
              and len(set(CASES)) == len(CASES) > 0 and batch["status"] == "passed"
              and all(c["status"] == "passed" for c in checks))
    report = {"version": 1, "scope": "offline_release_checks", "python": platform.python_version(),
              "source": before, "source_stable": stable, "checks": checks, "batch": batch}
    if args.include_retrieval:
        passed = passed and retrieval["status"] == "passed"
        report.update(version=2, retrieval=retrieval)
    report["status"] = "passed" if passed else "failed"
    print(json.dumps(report, sort_keys=True, indent=2))
    return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
