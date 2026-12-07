"""Read-only contracts for the narrowly authorized live acceptance adapter."""

from copy import deepcopy
from dataclasses import FrozenInstanceError
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aetheros.integrations.github.connector import GitHubResponse
from scripts import aetheros_live_github_acceptance as live


ACCEPTANCE_ID = "b7091b69-ad9b-463d-9b55-cb461e949682"


def manifest():
    selected = [{"path": path, "sha256": live.sha256("fixture:" + path)}
                for path in live.SELECTED_PATHS]
    selected[2]["sha256"] = live.SOURCE_BEFORE_SHA256
    selected[3]["sha256"] = live.sha256("")
    replacement = "# Exact reviewed source replacement\n"
    return {
        "version": 1, "acceptance_id": ACCEPTANCE_ID,
        "repository_full_name": live.REPOSITORY, "repository_id": live.REPOSITORY_ID,
        "actor_id": live.ACTOR_ID, "base_branch": "acceptance/phase141-baseline-" + ACCEPTANCE_ID,
        "base_sha": "b" * 40, "issue_number": live.ISSUE_NUMBER, "issue_digest": "c" * 64,
        "source_path": live.SOURCE_PATH, "source_before_sha256": live.SOURCE_BEFORE_SHA256,
        "replacement": replacement, "replacement_sha256": live.sha256(replacement),
        "selected_files": selected, "title": "Fix loss of Harness policy entries",
        "body": "Owner-reviewed regression fix for Issue #13.",
        "commit_message": "fix: reject non-string Harness policy keys",
        "author_name": "AetherOS Acceptance",
        "author_email": "aetheros-acceptance@users.noreply.github.com",
    }


def event_and_context():
    ref = "refs/heads/acceptance/phase141-live-" + ACCEPTANCE_ID
    event = {
        "created": True, "deleted": False, "before": "0" * 40, "after": "d" * 40,
        "ref": ref, "repository": {"id": live.REPOSITORY_ID, "full_name": live.REPOSITORY},
        "sender": {"id": live.ACTOR_ID},
    }
    context = {
        "GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "push", "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_REPOSITORY": live.REPOSITORY, "GITHUB_REPOSITORY_ID": str(live.REPOSITORY_ID),
        "GITHUB_ACTOR_ID": str(live.ACTOR_ID), "GITHUB_REF": ref, "GITHUB_SHA": event["after"],
        "GITHUB_SERVER_URL": "https://github.com", "GITHUB_API_URL": "https://api.github.com",
        "GITHUB_WORKFLOW_REF": live.REPOSITORY + "/" + live.WORKFLOW_PATH + "@" + ref,
        "GITHUB_WORKFLOW_SHA": event["after"], "GITHUB_RUN_ID": "123456789",
    }
    return event, context


class LiveManifestTests(unittest.TestCase):
    def test_exact_manifest_is_detached_immutable_and_content_bound(self):
        value = manifest()
        request = live.LiveAcceptanceRequest.from_dict(value)
        digest = request.digest
        self.assertEqual(request.to_dict(), value)
        value["selected_files"][0]["sha256"] = "e" * 64
        self.assertEqual(request.digest, digest)
        with self.assertRaises(FrozenInstanceError):
            request.base_sha = "e" * 40
        self.assertNotIn(request.replacement, repr(request))

    def test_manifest_cannot_broaden_repository_actor_issue_or_source_scope(self):
        for field, invalid in (
            ("version", True), ("version", 2), ("repository_full_name", "fork/AetherOS"),
            ("repository_id", str(live.REPOSITORY_ID)), ("repository_id", live.REPOSITORY_ID + 1),
            ("actor_id", live.ACTOR_ID + 1), ("actor_id", True),
            ("issue_number", live.ISSUE_NUMBER + 1), ("issue_number", True),
            ("source_path", "../schema.py"), ("source_before_sha256", "e" * 64),
            ("base_branch", "main"), ("base_sha", "B" * 40),
            ("acceptance_id", ACCEPTANCE_ID.upper()), ("acceptance_id", "../launch"),
            ("issue_digest", "sha256:" + "c" * 64),
            ("author_name", "Different author"), ("author_email", "other@example.invalid"),
        ):
            with self.subTest(field=field, invalid=invalid):
                value = manifest()
                value[field] = invalid
                with self.assertRaises(live.AcceptancePolicyError):
                    live.LiveAcceptanceRequest.from_dict(value)

    def test_closed_schema_rejects_missing_extra_duplicate_or_nonfinite_json(self):
        value = manifest()
        del value["body"]
        with self.assertRaises(live.AcceptancePolicyError):
            live.LiveAcceptanceRequest.from_dict(value)
        value = manifest()
        value["token"] = "MUST_NOT_BE_INTERPRETED"
        with self.assertRaises(live.AcceptancePolicyError):
            live.LiveAcceptanceRequest.from_dict(value)
        for raw in ('{"version":1,"version":1}', '{"version": NaN}',
                    '{"version": Infinity}', '{"nested":{"a":1,"a":2}}'):
            with self.subTest(raw=raw), self.assertRaises(live.AcceptancePolicyError):
                live.strict_json(raw)

    def test_selected_files_are_exact_sorted_digest_bound_non_expandable_paths(self):
        cases = []
        value = manifest()
        value["selected_files"].append({"path": "secrets.txt", "sha256": "f" * 64})
        cases.append(value)
        value = manifest()
        value["selected_files"][0]["path"] = "../aetheros/__init__.py"
        cases.append(value)
        value = manifest()
        value["selected_files"].reverse()
        cases.append(value)
        value = manifest()
        value["selected_files"][1] = deepcopy(value["selected_files"][0])
        cases.append(value)
        value = manifest()
        value["selected_files"][2]["sha256"] = "f" * 64
        cases.append(value)
        value = manifest()
        value["selected_files"][3]["sha256"] = "f" * 64
        cases.append(value)
        value = manifest()
        value["selected_files"][4]["content"] = "unreviewed test"
        cases.append(value)
        for index, value in enumerate(cases):
            with self.subTest(case=index), self.assertRaises(live.AcceptancePolicyError):
                live.LiveAcceptanceRequest.from_dict(value)

    def test_replacement_and_publication_text_are_bounded_and_exact(self):
        for field, value in (
            ("replacement", "tampered\n"), ("replacement", "x" * (16 * 1024 + 1)),
            ("replacement", "\ud800"), ("replacement_sha256", live.SOURCE_BEFORE_SHA256),
            ("title", " title"), ("title", "title\nnext"), ("title", "x" * 257),
            ("body", "secret\x00text"), ("commit_message", "bad\rmessage"),
        ):
            with self.subTest(field=field), self.assertRaises(live.AcceptancePolicyError):
                request = manifest()
                request[field] = value
                live.LiveAcceptanceRequest.from_dict(request)

    def test_request_file_cannot_be_symlink_oversized_or_fifo(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "request.json"
            target.write_text(json.dumps(manifest()))
            self.assertEqual(live.read_json(target), manifest())
            link = root / "link.json"
            link.symlink_to(target)
            with self.assertRaises(OSError):
                live.read_json(link)
            with self.assertRaises(live.AcceptancePolicyError):
                live.read_json(target, maximum=10)
            fifo = root / "pipe.json"
            os.mkfifo(fifo)
            with self.assertRaises(live.AcceptancePolicyError):
                live.read_json(fifo)


class LiveEventTests(unittest.TestCase):
    def setUp(self):
        self.request = live.LiveAcceptanceRequest.from_dict(manifest())

    def test_only_new_owner_branch_in_the_actual_actions_context_is_admitted(self):
        event, context = event_and_context()
        result = live.validate_event(self.request, event, context)
        self.assertEqual(result["run_attempt"], 1)
        self.assertEqual(result["sha"], event["after"])
        self.assertEqual(result["url"], f"https://github.com/{live.REPOSITORY}/actions/runs/123456789")

    def test_rerun_dispatch_pr_fork_and_normal_push_are_rejected(self):
        for key, value in (
            ("GITHUB_RUN_ATTEMPT", "2"), ("GITHUB_EVENT_NAME", "workflow_dispatch"),
            ("GITHUB_EVENT_NAME", "pull_request"), ("GITHUB_EVENT_NAME", "pull_request_target"),
            ("GITHUB_ACTIONS", "false"), ("GITHUB_ACTOR_ID", "1"),
            ("GITHUB_REPOSITORY", "fork/AetherOS"), ("GITHUB_REPOSITORY_ID", "1"),
            ("GITHUB_REF", "refs/heads/main"), ("GITHUB_SHA", "e" * 40),
            ("GITHUB_WORKFLOW_SHA", "e" * 40), ("GITHUB_WORKFLOW_REF", "unreviewed/workflow"),
            ("GITHUB_API_URL", "https://untrusted.invalid"), ("GITHUB_RUN_ID", "0"),
        ):
            event, context = event_and_context()
            context[key] = value
            with self.subTest(key=key, value=value), self.assertRaises(live.AcceptancePolicyError):
                live.validate_event(self.request, event, context)
        for key, value in (
            ("created", False), ("created", "true"), ("created", 1), ("deleted", True),
            ("before", "e" * 40), ("ref", "refs/heads/acceptance/phase141-live-another"),
            ("after", "0" * 40), ("after", "E" * 40),
        ):
            event, context = event_and_context()
            event[key] = value
            with self.subTest(key=key, value=value), self.assertRaises(live.AcceptancePolicyError):
                live.validate_event(self.request, event, context)

    def test_owner_environment_cannot_override_the_actual_event_sender_or_repository(self):
        for key, value in (
            ("sender", {"id": 999}), ("sender", {"id": str(live.ACTOR_ID)}),
            ("repository", {"id": 999, "full_name": live.REPOSITORY}),
            ("repository", {"id": live.REPOSITORY_ID, "full_name": "fork/AetherOS"}),
            ("sender", None), ("repository", []),
        ):
            event, context = event_and_context()
            event[key] = value
            with self.subTest(key=key), self.assertRaises(live.AcceptancePolicyError):
                live.validate_event(self.request, event, context)

    def test_main_reads_the_actual_event_file_and_blocks_before_transport_or_docker(self):
        event, context = event_and_context()
        event["created"] = False
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "acceptance").mkdir()
            (root / "acceptance/live-request.json").write_text(json.dumps(manifest()))
            event_path = root / "event.json"
            event_path.write_text(json.dumps(event))
            context.update({"GITHUB_EVENT_PATH": str(event_path),
                            "AETHEROS_LIVE_TOKEN": "SECRET_MUST_NEVER_APPEAR"})
            output = root / "report.json"
            with patch.object(live, "ROOT", root), patch.dict(os.environ, context, clear=True), \
                    patch.object(live, "GitHubHTTPTransport") as http, \
                    patch.object(live, "DockerTestBackend") as docker, \
                    patch("sys.stdout", new_callable=io.StringIO) as stdout:
                self.assertEqual(live.main(["--output", str(output)]), 1)
            http.assert_not_called()
            docker.assert_not_called()
            report = json.loads(output.read_text())
            self.assertEqual(report["status"], "blocked")
            self.assertEqual(report["real_github_write_attempts"], 0)
            self.assertNotIn("SECRET_MUST_NEVER_APPEAR", output.read_text() + stdout.getvalue())


class LiveSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.request = live.LiveAcceptanceRequest.from_dict(manifest())
        # Typed connector integrity is covered by test_github_connector. Here the
        # independent host policy rejects mismatched metadata before copying it.
        self.base = SimpleNamespace(
            repository_full_name=live.REPOSITORY, repository_id=live.REPOSITORY_ID,
            base_branch=self.request.base_branch, commit_sha=self.request.base_sha,
            files=tuple(SimpleNamespace(path=path, sha256=digest, mode="100644", content="fixture")
                        for path, digest in self.request.selected_files),
        )

    def test_remote_file_list_commit_and_each_content_digest_must_match(self):
        live.validate_remote_base(self.request, self.base)
        for name, value in (("repository_id", 1), ("base_branch", "main"),
                            ("commit_sha", "e" * 40), ("repository_full_name", "fork/AetherOS")):
            base = deepcopy(self.base)
            setattr(base, name, value)
            with self.subTest(name=name), self.assertRaises(live.AcceptancePolicyError):
                live.validate_remote_base(self.request, base)
        for index in range(len(self.base.files)):
            base = deepcopy(self.base)
            base.files[index].sha256 = "e" * 64
            with self.subTest(index=index), self.assertRaises(live.AcceptancePolicyError):
                live.validate_remote_base(self.request, base)
        for files in (self.base.files[:-1], tuple(reversed(self.base.files))):
            base = deepcopy(self.base)
            base.files = files
            with self.assertRaises(live.AcceptancePolicyError):
                live.validate_remote_base(self.request, base)

    def test_executable_or_oversized_selected_files_are_rejected(self):
        for name, value in (("mode", "100755"), ("mode", "120000"),
                            ("content", "x" * (16 * 1024 + 1))):
            base = deepcopy(self.base)
            setattr(base.files[0], name, value)
            with self.subTest(name=name), self.assertRaises(live.AcceptancePolicyError):
                live.validate_remote_base(self.request, base)

    def test_issue_is_open_in_exact_repository_and_matches_reviewed_snapshot(self):
        issue = SimpleNamespace(repository_full_name=live.REPOSITORY, repository_id=live.REPOSITORY_ID,
                                number=live.ISSUE_NUMBER, state="open", digest=self.request.issue_digest)
        live.validate_issue(self.request, issue)
        for name, value in (("state", "closed"), ("digest", "e" * 64), ("number", 14),
                            ("repository_id", 1), ("repository_full_name", "fork/AetherOS")):
            changed = deepcopy(issue)
            setattr(changed, name, value)
            with self.subTest(name=name), self.assertRaises(live.AcceptancePolicyError):
                live.validate_issue(self.request, changed)


class RecordingTransport:
    descriptor = {"type": "test-only"}

    def __init__(self, *, status=201, error=None):
        self.status = status
        self.error = error
        self.calls = []

    def request(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        if self.error is not None:
            raise self.error
        return GitHubResponse(self.status, {"private_provider_body": "NEVER_PUBLISH"})


class LiveTransportTests(unittest.TestCase):
    def test_no_write_without_review_or_outside_the_fixed_five_endpoints(self):
        delegate = RecordingTransport()
        observed = live.ObservedTransport(delegate)
        prefix = "/repos/" + live.REPOSITORY
        for method, path in (
            ("POST", prefix + "/git/blobs"), ("DELETE", prefix + "/git/refs/heads/main"),
            ("PATCH", prefix + "/pulls/1"), ("POST", prefix + "/issues"),
            ("POST", "/repos/other/repo/git/blobs"), ("GET", prefix + "-fork"),
        ):
            with self.subTest(method=method, path=path), self.assertRaises(live.AcceptancePolicyError):
                observed.request(method, path, {"body": "PRIVATE"})
        self.assertEqual(delegate.calls, [])
        self.assertEqual(observed.requests, [])

    def test_each_reviewed_write_is_attempted_once_in_fixed_order_and_status_is_sanitized(self):
        delegate = RecordingTransport()
        changed = []
        observed = live.ObservedTransport(delegate, changed=lambda: changed.append("persisted"))
        reviewed = []
        observed.before_mutation = reviewed.append
        endpoints = ("git/blobs", "git/trees", "git/commits", "git/refs", "pulls")
        for endpoint in endpoints:
            if endpoint == "pulls":
                delegate.status = 403
            observed.request("POST", "/repos/" + live.REPOSITORY + "/" + endpoint,
                             {"body": "SECRET_TOKEN_SOURCE_ISSUE"})
        self.assertEqual(reviewed, ["blob", "tree", "commit", "branch", "pull_request"])
        self.assertEqual(len(delegate.calls), 5)
        self.assertEqual(observed.requests[-1]["status"], 403)
        self.assertEqual(observed.mutation_count, 5)
        self.assertEqual(len(changed), 10)
        public = json.dumps(observed.requests)
        for forbidden in ("SECRET_TOKEN_SOURCE_ISSUE", "NEVER_PUBLISH", "private_provider_body",
                          "/repos/", "git/blobs"):
            self.assertNotIn(forbidden, public)
        with self.assertRaises(live.AcceptancePolicyError):
            observed.request("POST", "/repos/" + live.REPOSITORY + "/pulls", {})
        self.assertEqual(len(delegate.calls), 5)

    def test_lost_ack_is_recorded_without_retry_error_text_or_response_body(self):
        delegate = RecordingTransport(error=OSError("SECRET_TOKEN_PROVIDER_ERROR"))
        observed = live.ObservedTransport(delegate)
        observed.before_mutation = lambda stage: None
        with self.assertRaises(OSError):
            observed.request("POST", "/repos/" + live.REPOSITORY + "/git/blobs", {})
        self.assertEqual(len(delegate.calls), 1)
        self.assertTrue(observed.requests[0]["transport_error"])
        self.assertIsNone(observed.requests[0]["status"])
        self.assertNotIn("SECRET", json.dumps(observed.requests))
        with self.assertRaises(live.AcceptancePolicyError):
            observed.request("POST", "/repos/" + live.REPOSITORY + "/git/blobs", {})
        self.assertEqual(len(delegate.calls), 1)

    def test_failed_permit_or_step_check_never_calls_the_delegate(self):
        delegate = RecordingTransport()
        observed = live.ObservedTransport(delegate)

        def reject(_):
            raise live.AcceptancePolicyError("missing_durable_permit")

        observed.before_mutation = reject
        with self.assertRaises(live.AcceptancePolicyError):
            observed.request("POST", "/repos/" + live.REPOSITORY + "/git/blobs", {})
        self.assertEqual(delegate.calls, [])
        self.assertEqual(observed.mutation_count, 0)


if __name__ == "__main__":
    unittest.main()
