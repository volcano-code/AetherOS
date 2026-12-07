#!/usr/bin/env python3
"""Read-only follow-up for the exact draft PR published by run 47756967424.

Rebuild its original plan from pinned evidence and current GitHub reads. This
adapter cannot publish, retry delivery, or alter historical settlement records.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.integrations.github import GitHubConnector, GitHubHTTPTransport  # noqa: E402
from aetheros.tasks.github_delivery import _issue_footer  # noqa: E402
from scripts.aetheros_live_github_acceptance import (  # noqa: E402
    AcceptancePolicyError, LiveAcceptanceRequest, REPOSITORY, REPOSITORY_ID,
    SELECTED_PATHS, SOURCE_PATH, read_json, require, validate_remote_base,
)

ORIGINAL = ROOT / "docs/evidence/phase1-4-1-live-acceptance-2026-12-07.json"
MANIFEST = ROOT / "docs/evidence/phase1-4-1-live-request-2026-12-07.json"
OUTPUT = ROOT / "artifacts/observation/report.json"
ORIGINAL_SHA256 = "a070e5cdbf50ac2b7498bec8cb7e0f5038f5b4e65ac38989afefdb33dbc43b7e"
MANIFEST_DIGEST = "23c3c12ffbd582c0c676fa0289f2e9fc78d2d38b947ed3e8404b4736a0b48e6e"
PLAN_DIGEST = "37abbc6d0af234b308a68498540403101ef949017da509f52c076be4c3290458"
PR_NUMBER = 15
PR_URL = f"https://github.com/{REPOSITORY}/pull/{PR_NUMBER}"


class ReadOnlyTransport:
    """Deny writes before delegation; retain only method, status and fixed stage."""

    def __init__(self, delegate):
        self.delegate = delegate
        self.requests = []
        self.blocked_requests = 0

    @property
    def descriptor(self):
        # Preserve the original bearer transport identity for exact plan hashing.
        return self.delegate.descriptor

    def request(self, method, path, payload=None):
        if method != "GET" or payload is not None:
            self.blocked_requests += 1
            raise AcceptancePolicyError("read_only_request_required")
        prefix = "/repos/" + REPOSITORY
        require(type(path) is str and (path == prefix or path.startswith(prefix + "/")),
                "read_only_repository_required")
        require(len(self.requests) < 64, "read_only_request_limit")
        record = {"method": "GET", "status": None, "stage": "repository_read"}
        self.requests.append(record)
        response = self.delegate.request(method, path, payload)
        if type(response.status) is int and 100 <= response.status <= 599:
            record["status"] = response.status
        return response


def actions_context():
    ref = os.environ.get("GITHUB_REF", "")
    sha = os.environ.get("GITHUB_SHA", "")
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "")
    actor_id = os.environ.get("GITHUB_ACTOR_ID", "")
    expected = {
        "GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "push",
        "GITHUB_REPOSITORY": REPOSITORY, "GITHUB_REPOSITORY_ID": str(REPOSITORY_ID),
        "GITHUB_SERVER_URL": "https://github.com", "GITHUB_API_URL": "https://api.github.com",
        "GITHUB_WORKFLOW_REF": REPOSITORY + "/.github/workflows/github-observation.yml@" + ref,
        "GITHUB_WORKFLOW_SHA": sha,
    }
    require(all(os.environ.get(key) == value for key, value in expected.items())
            and re.fullmatch(r"refs/heads/acceptance/phase141-observe-[A-Za-z0-9._-]+", ref)
            and re.fullmatch(r"[0-9a-f]{40}", sha)
            and all(re.fullmatch(r"[1-9][0-9]{0,19}", value)
                    for value in (run_id, attempt, actor_id)), "actions_context_mismatch")
    return {"run_id": run_id, "run_attempt": int(attempt), "ref": ref, "sha": sha,
            "actor_id": int(actor_id),
            "url": f"https://github.com/{REPOSITORY}/actions/runs/{run_id}"}


def main():
    token = os.environ.pop("AETHEROS_READ_TOKEN", None)
    report = {
        "version": 1, "status": "blocked", "phase": "admission",
        "repository": REPOSITORY, "repository_id": REPOSITORY_ID,
        "python_version": sys.version.split()[0], "github_provider_simulated": False,
        "source_report_path": str(ORIGINAL.relative_to(ROOT)),
        "source_report_sha256": None, "manifest_digest": None,
        "historical_settlement_updated": False, "private_ledger_accessed": False,
        "automatic_write_retries": 0, "real_github_write_attempts": 0,
        "http_read_attempts": 0, "blocked_request_attempts": 0, "http": [],
    }
    transport = None
    try:
        original = read_json(ORIGINAL)
        original_sha256 = hashlib.sha256(ORIGINAL.read_bytes()).hexdigest()
        require(original_sha256 == ORIGINAL_SHA256, "original_report_digest_mismatch")
        request = LiveAcceptanceRequest.from_dict(read_json(MANIFEST))
        require(request.digest == MANIFEST_DIGEST
                and original["manifest_digest"] == request.digest, "manifest_digest_mismatch")
        delivery = original["delivery"]
        publication = delivery["publication"]
        require(original["status"] == "failed" and delivery["status"] == "published"
                and delivery["effect_status"] == "succeeded"
                and original["observation"]["status"] == "unknown"
                and publication["pr_number"] == PR_NUMBER and publication["pr_url"] == PR_URL,
                "original_outcome_mismatch")
        report.update({
            "source_report_sha256": original_sha256, "manifest_digest": request.digest,
            "acceptance_id": request.acceptance_id,
            "original": {
                "status": original["status"], "actions": original["actions"],
                "delivery_status": delivery["status"], "effect_status": delivery["effect_status"],
                "observation": original["observation"],
                "real_github_write_attempts": original["real_github_write_attempts"],
                "progress_events": delivery["progress_events"],
            },
            "actions": actions_context(),
        })
        require(bool(token), "explicit_read_token_missing")
        transport = ReadOnlyTransport(GitHubHTTPTransport(token))
        del token
        connector = GitHubConnector(REPOSITORY, REPOSITORY_ID, transport)
        report["phase"] = "baseline_read"
        base = connector.read_base(request.base_branch, SELECTED_PATHS)
        validate_remote_base(request, base)
        require(base.tree_sha == original["base_tree_sha"], "baseline_tree_mismatch")
        response = transport.request(
            "GET", f"/repos/{REPOSITORY}/git/commits/{delivery['commit_sha']}",
        )
        require(response.status == 200 and isinstance(response.data, dict)
                and response.data.get("sha") == delivery["commit_sha"], "original_commit_missing")
        report["phase"] = "plan_reconstruction"
        plan = connector.build_plan(
            base, delivery["run_id"], {SOURCE_PATH: request.replacement},
            title=request.title,
            body=request.body + _issue_footer({
                "issue": {"issue_url": original["issue"]["url"],
                          "issue_digest": request.issue_digest},
                "test_evidence_digest": original["tests"]["evidence_digest"],
            }),
            commit_message=request.commit_message, author_name=request.author_name,
            author_email=request.author_email, committed_at=response.data["author"]["date"],
        )
        require(plan.digest == PLAN_DIGEST == delivery["plan_digest"], "plan_digest_mismatch")
        identities = ("run_id", "commit_sha", "tree_sha", "blob_sha", "head_branch")
        require(all(getattr(plan, key) == delivery[key] for key in identities),
                "plan_object_mismatch")
        report.update({key: getattr(plan, key) for key in identities})
        report.update({"plan_digest": plan.digest, "base_sha": base.commit_sha,
                       "base_tree_sha": base.tree_sha, "base_branch": base.base_branch,
                       "committed_at": plan.committed_at, "selected_files_verified": len(base.files),
                       "phase": "read_only_observation"})
        observation = connector.observe(plan)
        report["observation"] = observation.to_dict()
        require(observation.status == "matched" and observation.pr_number == PR_NUMBER
                and observation.pr_url == PR_URL
                and all(getattr(observation, key) == delivery[key]
                        for key in ("run_id", "commit_sha", "tree_sha", "head_branch")),
                "existing_delivery_not_matched")
        require(transport.blocked_requests == 0
                and all(item["method"] == "GET" for item in transport.requests),
                "read_only_boundary_violated")
        report.update({"status": "passed", "phase": "completed"})
    except Exception as error:
        report["status"] = "failed" if transport is not None else "blocked"
        report["error"] = {
            "type": type(error).__name__,
            "code": str(error) if isinstance(error, AcceptancePolicyError)
            else "read_only_observation_failed",
        }
    if transport is not None:
        report.update({"http": transport.requests, "http_read_attempts": len(transport.requests),
                       "blocked_request_attempts": transport.blocked_requests,
                       "real_github_write_attempts": sum(
                           item["method"] != "GET" for item in transport.requests)})
    report["observed_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print("AETHEROS_READ_ONLY_OBSERVATION_REPORT=" + json.dumps(report, sort_keys=True))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
