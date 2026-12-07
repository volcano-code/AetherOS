"""GitHub protocol contracts; fixture writes real local Git objects, no network."""

import base64
from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from aetheros.integrations.github import (
    GitHubBase, GitHubConnector, GitHubDeliveryPlan, GitHubError,
    GitHubHTTPTransport, GitHubObservation, GitHubPublication, GitHubResponse,
)
from aetheros.integrations.github.connector import _MAX_RESPONSE
from aetheros.ledger.models import canonical_json
from scripts.ci.github_fixture import GitHubFixture


class GitHubConnectorTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.files = {
            "src/example.py": "answer = 41\n",
            "tests/test_example.py": "assert answer == 42\n",
            "untested/config.txt": "preserve private sibling\n",
            "src.py": "root sibling sorts before directory\n",
        }
        self.peer = GitHubFixture(
            self.root, self.files, repository_full_name="example/project", repository_id=123,
        )
        self.connector = GitHubConnector("example/project", 123, self.peer)
        self.base = self.connector.read_base("main", ["src/example.py", "tests/test_example.py"])
        self.plan = self.connector.build_plan(
            self.base, str(uuid4()), {"src/example.py": "answer = 42\n"},
            title="Correct answer", body="Reviewed source and test evidence",
            commit_message="Fix example answer", author_name="AetherOS Test",
            author_email="agent@example.invalid",
            committed_at=datetime(2026, 12, 4, 0, 0, 0, 123456, timezone.utc),
        )

    def tearDown(self):
        self.temporary.cleanup()

    def test_exact_tree_commit_and_untouched_files_checked_by_real_git(self):
        result = self.connector.publish(self.plan)
        self.assertEqual(result.status, "published")
        self.assertEqual(self.peer.mutation_count, 5)
        self.assertEqual(self.peer.refs["main"], self.base.commit_sha)
        self.assertEqual(self.peer.refs[self.plan.head_branch], self.plan.commit_sha)
        self.assertEqual(self.peer.read_file(result.commit_sha, "src/example.py"), "answer = 42\n")
        for path in self.files:
            if path != "src/example.py":
                self.assertEqual(self.peer.read_file(result.commit_sha, path), self.files[path])
        raw = self.peer._git("cat-file", "commit", result.commit_sha)
        self.assertIn(("tree " + self.plan.tree_sha).encode(), raw)
        self.assertTrue(raw.endswith(self.plan.commit_message.encode()))
        self.assertEqual(self.plan.committed_at, "2026-12-04T00:00:00Z")
        self.assertNotIn(b"123456", raw)

    def test_callbacks_bracket_five_mutations_with_only_bounded_identities(self):
        events = []

        def progress(event):
            with self.assertRaises(TypeError):
                event["phase"] = "changed"
            events.append(dict(event))
            expected = len(events) // 2
            self.assertEqual(self.peer.mutation_count, expected)

        self.assertEqual(self.connector.publish(self.plan, progress).status, "published")
        expected = [(stage, phase) for stage in ("blob", "tree", "commit", "branch", "pull_request")
                    for phase in ("before", "after")]
        self.assertEqual([(e["stage"], e["phase"]) for e in events], expected)
        self.assertTrue(all(set(e) == {"stage", "phase", "expected_sha", "pr_number"} for e in events))
        self.assertNotIn(self.plan.replacement, canonical_json(events))
        self.assertNotIn(self.plan.body, canonical_json(events))
        self.assertEqual(events[-1]["pr_number"], 1)

    def test_exact_serialized_models_reject_extra_fields_and_content_tamper(self):
        self.assertEqual(GitHubBase.from_dict(self.base.to_dict()), self.base)
        self.assertEqual(GitHubDeliveryPlan.from_dict(self.plan.to_dict()), self.plan)
        for changed in (
            {**self.plan.to_dict(), "extra": True},
            {**self.plan.to_dict(), "connector_digest": "a" * 64},
            {**self.plan.to_dict(), "committed_at": "2026-12-04T00:00:00.000000Z"},
        ):
            with self.subTest(changed=sorted(changed)), self.assertRaises(ValueError):
                GitHubDeliveryPlan.from_dict(changed)
        value = self.base.to_dict()
        value["files"][0]["content"] += "tamper"
        with self.assertRaises(ValueError):
            GitHubBase.from_dict(value)
        value = self.base.to_dict()
        value["trees"][0]["entries"].pop()
        with self.assertRaises(ValueError):
            GitHubBase.from_dict(value)

    def test_plan_models_are_immutable_and_detached_from_serialized_objects(self):
        with self.assertRaises(FrozenInstanceError):
            self.plan.title = "changed"
        value = self.plan.to_dict()
        restored = GitHubDeliveryPlan.from_dict(value)
        digest = restored.digest
        value["base"]["files"][0]["content"] = "different"
        self.assertEqual(restored.digest, digest)
        self.assertNotIn("different", canonical_json(restored.to_dict()))

    def test_one_changed_existing_file_only(self):
        for replacements in ({}, {"src/example.py": self.files["src/example.py"]},
                             {"new.py": "new"}, {"src/example.py": "new", "tests/test_example.py": "new"}):
            with self.subTest(replacements=replacements), self.assertRaises(ValueError):
                self.connector.build_plan(
                    self.base, str(uuid4()), replacements, title="test", body="review",
                    commit_message="change", author_name="Agent", author_email="a@example.invalid",
                    committed_at="2026-12-04T00:00:00Z",
                )
        self.assertEqual(self.peer.mutation_count, 0)

    def test_repository_retarget_or_policy_change_rejected_without_write(self):
        for field, value in (("id", 999), ("full_name", "attacker/project"), ("archived", True)):
            with self.subTest(field=field):
                def changed(method, path, payload, response):
                    if method == "GET" and path == self.peer.prefix:
                        return GitHubResponse(200, {**response.data, field: value})
                    return response
                self.peer.response_hook = changed
                result = self.connector.publish(self.plan)
                self.assertEqual(result.status, "rejected")
        self.assertEqual(self.peer.mutation_count, 0)
        other = GitHubConnector("example/project", 124, self.peer)
        with self.assertRaises(GitHubError):
            other.publish(self.plan)
        self.assertEqual(self.peer.mutation_count, 0)

    def test_base_moved_before_publication_rejected(self):
        self.peer.refs["main"] = "a" * 40
        self.assertEqual(self.connector.publish(self.plan).status, "rejected")
        self.assertEqual(self.peer.mutation_count, 0)

    def test_existing_identical_branch_is_never_adopted(self):
        self.peer.refs[self.plan.head_branch] = self.plan.commit_sha
        self.assertEqual(self.connector.publish(self.plan).status, "rejected")
        self.assertEqual(self.peer.mutation_count, 0)

    def test_lost_ack_at_each_step_stops_immediately_without_retry(self):
        for index, stage in enumerate(("blob", "tree", "commit", "branch", "pull_request"), 1):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as directory:
                peer = GitHubFixture(directory, self.files, repository_full_name="example/project",
                                     repository_id=123)
                connector = GitHubConnector("example/project", 123, peer)
                peer.lose_ack_at = stage
                result = connector.publish(self.plan)
                self.assertEqual(result.status, "unknown")
                self.assertEqual(result.stage, stage)
                self.assertEqual(peer.mutation_count, index)
                before = peer.mutation_count
                observation = connector.observe(self.plan)
                self.assertEqual(peer.mutation_count, before)
                self.assertEqual(observation.status, "matched" if stage == "pull_request" else
                                 "diverged" if stage == "branch" else "absent")

    def test_after_callback_failure_preserves_uncertainty_and_stops(self):
        def fail(event):
            if event["stage"] == "tree" and event["phase"] == "after":
                raise RuntimeError("ledger unavailable")
        self.assertEqual(self.connector.publish(self.plan, fail).status, "unknown")
        self.assertEqual(self.peer.mutation_count, 2)

    def test_before_first_write_callback_failure_has_no_external_effect(self):
        def fail(_):
            raise RuntimeError("ledger unavailable")
        self.assertEqual(self.connector.publish(self.plan, fail).status, "rejected")
        self.assertEqual(self.peer.mutation_count, 0)

    def test_before_later_write_callback_failure_remains_unknown(self):
        def fail(event):
            if event["stage"] == "branch" and event["phase"] == "before":
                raise RuntimeError("ledger unavailable")
        self.assertEqual(self.connector.publish(self.plan, fail).status, "unknown")
        self.assertEqual(self.peer.mutation_count, 3)

    def test_created_object_identity_mismatch_stops_before_next_write(self):
        for index, suffix in enumerate(("/git/blobs", "/git/trees", "/git/commits"), 1):
            with self.subTest(suffix=suffix), tempfile.TemporaryDirectory() as directory:
                peer = GitHubFixture(directory, self.files, repository_full_name="example/project",
                                     repository_id=123)
                def changed(method, path, payload, response):
                    if method == "POST" and path.endswith(suffix):
                        return GitHubResponse(201, {**response.data, "sha": "a" * 40})
                    return response
                peer.response_hook = changed
                result = GitHubConnector("example/project", 123, peer).publish(self.plan)
                self.assertEqual(result.status, "unknown")
                self.assertEqual(peer.mutation_count, index)

    def test_commit_extra_parent_or_changed_metadata_is_unknown(self):
        for field, value in (("parents", [{"sha": self.base.commit_sha}, {"sha": "b" * 40}]),
                             ("message", "unapproved message"), ("author", {"name": "attacker"})):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as directory:
                peer = GitHubFixture(directory, self.files, repository_full_name="example/project",
                                     repository_id=123)
                def changed(method, path, payload, response):
                    if method == "POST" and path.endswith("/git/commits"):
                        return GitHubResponse(201, {**response.data, field: value})
                    return response
                peer.response_hook = changed
                result = GitHubConnector("example/project", 123, peer).publish(self.plan)
                self.assertEqual(result.status, "unknown")
                self.assertEqual(peer.mutation_count, 3)

    def test_base_moves_after_objects_before_branch_stops_visible_write(self):
        def progress(event):
            if event["stage"] == "commit" and event["phase"] == "after":
                self.peer.refs["main"] = "b" * 40
        self.assertEqual(self.connector.publish(self.plan, progress).status, "unknown")
        self.assertEqual(self.peer.mutation_count, 3)
        self.assertNotIn(self.plan.head_branch, self.peer.refs)

    def test_branch_race_collision_stops_without_overwrite(self):
        def progress(event):
            if event["stage"] == "commit" and event["phase"] == "after":
                self.peer.refs[self.plan.head_branch] = "b" * 40
        self.assertEqual(self.connector.publish(self.plan, progress).status, "unknown")
        self.assertEqual(self.peer.mutation_count, 3)
        self.assertEqual(self.peer.refs[self.plan.head_branch], "b" * 40)

    def test_head_moves_after_creation_stops_before_pr(self):
        def progress(event):
            if event["stage"] == "branch" and event["phase"] == "after":
                self.peer.refs[self.plan.head_branch] = "b" * 40
        self.assertEqual(self.connector.publish(self.plan, progress).status, "unknown")
        self.assertEqual(self.peer.mutation_count, 4)

    def test_base_moves_after_pr_creation_never_claims_success(self):
        def progress(event):
            if event["stage"] == "pull_request" and event["phase"] == "after":
                self.peer.refs["main"] = "b" * 40
        result = self.connector.publish(self.plan, progress)
        self.assertEqual(result.status, "unknown")
        self.assertEqual(result.pr_number, 1)
        self.assertEqual(self.peer.mutation_count, 5)
        self.assertEqual(self.connector.observe(self.plan).status, "diverged")

    def test_wrong_draft_title_body_target_or_url_cannot_pass(self):
        fields = [
            ("draft", False), ("title", "unreviewed"), ("body", "changed"),
            ("html_url", "https://attacker.invalid/pull/1"),
            ("maintainer_can_modify", True), ("merged", True),
            ("base", {"ref": "other", "sha": self.base.commit_sha,
                      "repo": {"id": 123, "full_name": "example/project"}}),
        ]
        for field, value in fields:
            with self.subTest(field=field), tempfile.TemporaryDirectory() as directory:
                peer = GitHubFixture(directory, self.files, repository_full_name="example/project",
                                     repository_id=123)
                def changed(method, path, payload, response):
                    if method == "POST" and path.endswith("/pulls"):
                        return GitHubResponse(201, {**response.data, field: value})
                    return response
                peer.response_hook = changed
                result = GitHubConnector("example/project", 123, peer).publish(self.plan)
                self.assertEqual(result.status, "unknown")
                self.assertEqual(peer.mutation_count, 5)

    def test_repeated_publish_never_overwrites_or_reopens_pr(self):
        first = self.connector.publish(self.plan)
        self.assertEqual(first.status, "published")
        second = self.connector.publish(self.plan)
        self.assertEqual(second.status, "rejected")
        self.assertEqual(self.peer.mutation_count, 5)
        self.assertEqual(len(self.peer.pulls), 1)

    def test_observation_read_only_and_duplicate_matching_candidates_rejected(self):
        self.assertEqual(self.connector.observe(self.plan).status, "absent")
        self.connector.publish(self.plan)
        before = self.peer.mutation_count
        observation = self.connector.observe(self.plan)
        self.assertEqual(observation.status, "matched")
        self.assertEqual(GitHubObservation.from_dict(observation.to_dict()), observation)
        self.peer.pulls[2] = {**self.peer.pulls[1], "number": 2,
                              "html_url": "https://github.com/example/project/pull/2"}
        self.assertEqual(self.connector.observe(self.plan).status, "diverged")
        self.assertEqual(self.peer.mutation_count, before)

    def test_observation_verifies_detail_after_realistic_partial_list_entry(self):
        self.assertEqual(self.connector.publish(self.plan).status, "published")
        writes_before = self.peer.mutation_count
        self.peer.calls.clear()
        summaries = []

        def capture(method, path, payload, response):
            if method == "GET" and path.startswith(self.peer.prefix + "/pulls?"):
                summaries.extend(response.data)
            return response

        self.peer.response_hook = capture
        observation = self.connector.observe(self.plan)
        self.assertEqual(observation.status, "matched")
        self.assertEqual(observation.pr_number, 1)
        self.assertEqual(len(summaries), 1)
        self.assertNotIn("maintainer_can_modify", summaries[0])
        self.assertNotIn("merged", summaries[0])
        self.assertIn(self.peer.prefix + "/pulls/1", [call["path"] for call in self.peer.calls])
        self.assertTrue(all(call["method"] == "GET" for call in self.peer.calls))
        self.assertEqual(self.peer.mutation_count, writes_before)

    def test_observation_rejects_missing_or_invalid_candidate_identity_before_detail(self):
        self.assertEqual(self.connector.publish(self.plan).status, "published")
        writes_before = self.peer.mutation_count
        candidates = [None, [], {}, {"number": 1}]
        candidates.extend({"number": number, "html_url": "https://github.com/example/project/pull/1"}
                          for number in (None, True, 0, -1, "1", 1.0, "../1"))
        candidates.append({"number": 1, "html_url": "https://attacker.invalid/pull/1"})
        for candidate in candidates:
            with self.subTest(candidate=candidate):
                self.peer.calls.clear()

                def change_list(method, path, payload, response):
                    if method == "GET" and path.startswith(self.peer.prefix + "/pulls?"):
                        return GitHubResponse(200, [candidate])
                    return response

                self.peer.response_hook = change_list
                observation = self.connector.observe(self.plan)
                self.assertEqual(observation.status, "unknown")
                self.assertIsNone(observation.pr_number)
                self.assertFalse(any(call["path"].startswith(self.peer.prefix + "/pulls/")
                                     for call in self.peer.calls))
                self.assertTrue(all(call["method"] == "GET" for call in self.peer.calls))
                self.assertEqual(self.peer.mutation_count, writes_before)

    def test_observation_rejects_detail_drift_even_when_list_candidate_matches(self):
        self.assertEqual(self.connector.publish(self.plan).status, "published")
        writes_before = self.peer.mutation_count
        changes = [
            (("draft",), False), (("state",), "closed"), (("merged",), True),
            (("maintainer_can_modify",), True), (("maintainer_can_modify",), None),
            (("title",), "changed"), (("body",), "changed"),
            (("html_url",), "https://attacker.invalid/pull/1"),
        ]
        for role in ("head", "base"):
            changes.extend([
                ((role, "ref"), "other"), ((role, "sha"), "b" * 40),
                ((role, "repo", "id"), 999), ((role, "repo", "full_name"), "other/repository"),
            ])
        for keys, value in changes:
            with self.subTest(keys=keys, value=value):
                self.peer.calls.clear()

                def change_detail(method, path, payload, response):
                    if method == "GET" and path == self.peer.prefix + "/pulls/1":
                        detail = deepcopy(response.data)
                        target = detail
                        for key in keys[:-1]:
                            target = target[key]
                        target[keys[-1]] = value
                        return GitHubResponse(200, detail)
                    return response

                self.peer.response_hook = change_detail
                self.assertEqual(self.connector.observe(self.plan).status, "unknown")
                self.assertIn(self.peer.prefix + "/pulls/1", [call["path"] for call in self.peer.calls])
                self.assertTrue(all(call["method"] == "GET" for call in self.peer.calls))
                self.assertEqual(self.peer.mutation_count, writes_before)

    def test_observation_cannot_substitute_another_pr_detail_for_the_candidate(self):
        self.assertEqual(self.connector.publish(self.plan).status, "published")
        writes_before = self.peer.mutation_count
        self.peer.calls.clear()

        def substitute(method, path, payload, response):
            if method == "GET" and path == self.peer.prefix + "/pulls/1":
                return GitHubResponse(200, {
                    **response.data, "number": 2,
                    "html_url": "https://github.com/example/project/pull/2",
                })
            return response

        self.peer.response_hook = substitute
        observation = self.connector.observe(self.plan)
        self.assertEqual(observation.status, "unknown")
        self.assertIsNone(observation.pr_number)
        self.assertTrue(all(call["method"] == "GET" for call in self.peer.calls))
        self.assertEqual(self.peer.mutation_count, writes_before)

    def test_receipts_closed_schema_and_invariants(self):
        result = self.connector.publish(self.plan)
        self.assertEqual(GitHubPublication.from_dict(result.to_dict()), result)
        for changes in ({"extra": 1}, {"status": "succeeded"}, {"pr_number": True},
                        {"pr_url": "http://github.com/example/project/pull/1"},
                        {"stage": "blob"}, {"head_branch": "main"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                GitHubPublication.from_dict({**result.to_dict(), **changes})
        observation = self.connector.observe(self.plan).to_dict()
        with self.assertRaises(ValueError):
            GitHubObservation.from_dict({**observation, "status": "absent"})

    def test_selected_symlink_and_directory_file_are_rejected_with_valid_git_hashes(self):
        original = self.base.files[0]
        for mode in ("120000", "100755"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                peer = GitHubFixture(directory, self.files, repository_full_name="example/project",
                                     repository_id=123)
                tree = peer._write_tree(peer.base_tree, [{
                    "path": original.path, "mode": mode, "type": "blob", "sha": original.blob_sha,
                }])
                current = peer._commit(peer.base_sha)
                peer.refs["main"] = peer._write_commit({
                    "tree": tree, "parents": [peer.base_sha], "message": "Change mode",
                    "author": current["author"], "committer": current["committer"],
                })
                connector = GitHubConnector("example/project", 123, peer)
                if mode == "120000":
                    with self.assertRaisesRegex(GitHubError, "github_file_type_rejected"):
                        connector.read_base("main", [original.path])
                else:
                    base = connector.read_base("main", [original.path])
                    plan = connector.build_plan(
                        base, str(uuid4()), {original.path: "changed\n"}, title="Executable edit",
                        body="Preserve executable mode", commit_message="Edit executable",
                        author_name="Agent", author_email="agent@example.invalid",
                        committed_at="2026-12-04T00:00:00Z",
                    )
                    self.assertEqual(connector.publish(plan).status, "published")
                    raw = peer._git("ls-tree", plan.commit_sha, original.path)
                    self.assertTrue(raw.startswith(b"100755 "))
        with self.assertRaises(GitHubError):
            self.connector.read_base("main", ["src"])

    def test_read_base_rejects_truncation_and_wrong_tree_hash(self):
        for changes in ({"truncated": True}, {"sha": "b" * 40}, {"tree": []}):
            with self.subTest(changes=changes):
                def changed(method, path, payload, response):
                    if method == "GET" and "/git/trees/" in path:
                        return GitHubResponse(200, {**response.data, **changes})
                    return response
                self.peer.response_hook = changed
                with self.assertRaises((GitHubError, ValueError)):
                    self.connector.read_base("main", ["src/example.py"])
        self.assertEqual(self.peer.mutation_count, 0)

    def test_read_base_rejects_blob_digest_size_encoding_and_missing_paths(self):
        for changes in ({"sha": "b" * 40}, {"size": 0}, {"encoding": "utf8"},
                        {"content": base64.b64encode(b"changed").decode()},
                        {"content": "not valid base64!"}):
            with self.subTest(changes=changes):
                def changed(method, path, payload, response):
                    if method == "GET" and "/git/blobs/" in path:
                        return GitHubResponse(200, {**response.data, **changes})
                    return response
                self.peer.response_hook = changed
                with self.assertRaises((GitHubError, ValueError)):
                    self.connector.read_base("main", ["src/example.py"])
        self.peer.response_hook = None
        with self.assertRaises(GitHubError):
            self.connector.read_base("main", ["missing.py"])

    def test_read_base_rejects_movement_during_snapshot(self):
        def changed(method, path, payload, response):
            if method == "GET" and "/git/blobs/" in path:
                self.peer.refs["main"] = "b" * 40
            return response
        self.peer.response_hook = changed
        with self.assertRaisesRegex(GitHubError, "github_base_changed"):
            self.connector.read_base("main", ["src/example.py"])

    def test_file_base_digest_matches_sha256_and_duplicate_paths_rejected(self):
        for item in self.base.files:
            self.assertEqual(item.sha256, hashlib.sha256(self.files[item.path].encode()).hexdigest())
        for paths in ([], ["src/example.py", "src/example.py"], ["../escape"],
                      ["/absolute"], ["src\\example.py"], ["src/.git/config"]):
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                self.connector.read_base("main", paths)

    def test_repository_branch_and_identity_input_validation(self):
        for repo in ("../other", "owner/repo/extra", "https://github.com/owner/repo",
                     "owner/repo.git", "owner/..", "owner/repo?query"):
            with self.subTest(repo=repo), self.assertRaises(ValueError):
                GitHubConnector(repo, 1, self.peer)
        for branch in ("../main", "main..x", "main.lock", "main/../x", "main?query", "-main"):
            with self.subTest(branch=branch), self.assertRaises(ValueError):
                self.connector.read_base(branch, ["src/example.py"])
        for values in ({"author_name": "evil\nname"}, {"author_email": "evil@example.com\nInjected"},
                       {"title": "title\nextra"}, {"body": "text\0"}, {"committed_at": "yesterday"}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                replace(self.plan, **values)

    def test_immutable_connector_policy_and_transport_descriptor_drift(self):
        for field, value in (("repository_id", 999), ("_transport", None), ("_config", None)):
            with self.subTest(field=field), self.assertRaises(AttributeError):
                setattr(self.connector, field, value)
        self.peer.descriptor = {"type": "changed-transport"}
        self.assertEqual(self.connector.publish(self.plan).status, "rejected")
        self.assertEqual(self.peer.mutation_count, 0)


class GitHubHTTPTransportTests(unittest.TestCase):
    def setUp(self):
        self.token = "private-fixture-credential"
        self.transport = GitHubHTTPTransport(self.token, timeout_seconds=3)

    def connection(self, *, status=200, body=b'{"id":123}', content_type="application/json"):
        response = Mock()
        response.status = status
        response.read.return_value = body
        response.getheader.return_value = content_type
        connection = Mock()
        connection.getresponse.return_value = response
        return connection, response

    def test_fixed_tls_origin_headers_and_no_ambient_proxy(self):
        connection, response = self.connection()
        with patch("http.client.HTTPSConnection", return_value=connection) as constructor, \
                patch.dict("os.environ", {"HTTPS_PROXY": "http://attacker.invalid",
                                          "GITHUB_TOKEN": "ambient-do-not-use"}):
            result = self.transport.request("GET", "/repos/example/project")
        self.assertEqual(result, GitHubResponse(200, {"id": 123}))
        self.assertEqual(constructor.call_args.args, ("api.github.com",))
        self.assertEqual(constructor.call_args.kwargs["timeout"], 3.0)
        headers = connection.request.call_args.kwargs["headers"]
        self.assertEqual(headers["Authorization"], "Bearer " + self.token)
        self.assertEqual(headers["X-GitHub-Api-Version"], "2026-03-10")
        self.assertEqual(headers["Accept-Encoding"], "identity")
        response.read.assert_called_once_with(_MAX_RESPONSE + 1)
        connection.close.assert_called_once()
        self.assertNotIn(self.token, repr(self.transport))
        self.assertNotIn(self.token, canonical_json(self.transport.descriptor))

    def test_no_redirect_or_status_retry_and_error_body_is_discarded(self):
        for status in (301, 302, 307, 308, 403, 429, 500, 503):
            with self.subTest(status=status):
                connection, _ = self.connection(status=status, body=self.token.encode())
                with patch("http.client.HTTPSConnection", return_value=connection):
                    if 300 <= status < 400:
                        with self.assertRaises(GitHubError) as error:
                            self.transport.request("POST", "/repos/example/project/git/blobs", {"content": "x"})
                        self.assertNotIn(self.token, str(error.exception))
                    else:
                        result = self.transport.request("POST", "/repos/example/project/git/blobs", {"content": "x"})
                        self.assertEqual(result, GitHubResponse(status, None))
                self.assertEqual(connection.request.call_count, 1)
                connection.close.assert_called_once()

    def test_timeout_exception_is_sanitized_without_retry(self):
        connection, _ = self.connection()
        connection.getresponse.side_effect = OSError("secret " + self.token)
        with patch("http.client.HTTPSConnection", return_value=connection):
            with self.assertRaisesRegex(GitHubError, "^github_transport_uncertain$") as error:
                self.transport.request("GET", "/repos/example/project")
        self.assertNotIn(self.token, str(error.exception))
        self.assertIsNone(error.exception.__cause__)
        self.assertEqual(connection.request.call_count, 1)

    def test_json_duplicates_nonfinite_invalid_utf8_and_non_json_rejected(self):
        for body in (b'{"id":1,"id":2}', b'{"value":NaN}', b'{"value":Infinity}',
                     b"\xff", b"not-json"):
            with self.subTest(body=body):
                connection, _ = self.connection(body=body)
                with patch("http.client.HTTPSConnection", return_value=connection):
                    with self.assertRaises(GitHubError):
                        self.transport.request("GET", "/repos/example/project")
        connection, _ = self.connection(content_type="text/html")
        with patch("http.client.HTTPSConnection", return_value=connection), self.assertRaises(GitHubError):
            self.transport.request("GET", "/repos/example/project")

    def test_oversized_response_rejected_and_connection_closed(self):
        connection, _ = self.connection(body=b"x" * (_MAX_RESPONSE + 1))
        with patch("http.client.HTTPSConnection", return_value=connection):
            with self.assertRaisesRegex(GitHubError, "github_response_too_large"):
                self.transport.request("GET", "/repos/example/project")
        connection.close.assert_called_once()

    def test_no_ambient_credential_and_anonymous_writes_rejected(self):
        anonymous = GitHubHTTPTransport()
        connection, _ = self.connection()
        with patch("http.client.HTTPSConnection", return_value=connection), \
                patch.dict("os.environ", {"GITHUB_TOKEN": self.token}):
            anonymous.request("GET", "/repos/example/project")
            with self.assertRaisesRegex(GitHubError, "github_write_requires_credential"):
                anonymous.request("POST", "/repos/example/project/git/blobs", {})
        self.assertNotIn("Authorization", connection.request.call_args.kwargs["headers"])
        self.assertEqual(connection.request.call_count, 1)

    def test_method_endpoint_and_header_injection_rejected_before_connection(self):
        with patch("http.client.HTTPSConnection") as constructor:
            for method, path in (
                ("DELETE", "/repos/example/project"), ("PUT", "/repos/example/project"),
                ("GET", "https://attacker.invalid/repos/example/project"),
                ("GET", "//attacker.invalid/repos/example/project"),
                ("GET", "/repos/example/project\r\nAuthorization: injected"),
                ("GET", "/repos/example/project#fragment"), ("GET", "/repos/example\\project"),
            ):
                with self.subTest(method=method, path=path), self.assertRaises(GitHubError):
                    self.transport.request(method, path)
            constructor.assert_not_called()

    def test_token_and_timeout_validation_and_frozen_transport(self):
        for token in ("", "x\nInjected", "x y", "\x7f", 42):
            with self.subTest(token=token), self.assertRaises(ValueError):
                GitHubHTTPTransport(token)
        for timeout in (True, 0, 31, float("nan"), float("inf"), "1"):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                GitHubHTTPTransport(timeout_seconds=timeout)
        with self.assertRaises(FrozenInstanceError):
            self.transport.token = "changed"


if __name__ == "__main__":
    unittest.main()
