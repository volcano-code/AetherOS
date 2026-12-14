#!/usr/bin/env python3
"""Apply a reviewed workbench patch to a clean Git index. Only Docker executes the candidate."""

import argparse
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.effects.gateway import content_digest  # noqa: E402
from aetheros.evaluation.agent_cases import PUBLIC  # noqa: E402
from aetheros.evaluation import grade  # noqa: E402
from aetheros.integrations.hermes.workspace_client import parse_protocol_json  # noqa: E402
from aetheros.testing.backend import DockerTestBackend  # noqa: E402
from aetheros.workbench.host import REPOSITORY_ID, sources  # noqa: E402
from aetheros.workbench.patch import MODEL, PIN, digest, patch_text  # noqa: E402
from aetheros.workbench.queue import _issue, _uuid  # noqa: E402
from aetheros.workspaces.files import WorkspaceEdit  # noqa: E402
from scripts.ci.github_fixture import GitHubFixture  # noqa: E402


def require(test):
    if not test:
        raise ValueError("patch mismatch")


def restore(bundle):
    require(bundle["version"] == 1 and bundle["model"] == MODEL and bundle["manifest_sha256"] == PIN)
    require(type(bundle["issue"]) is int)
    issue = _issue(bundle["issue"])
    require(issue["case_id"] == bundle["case"])
    task = PUBLIC[issue["case_id"]]
    patch = bundle["patch"]
    require(len(patch.encode()) <= 131072 and digest(patch) == bundle["patch_sha256"])
    require(patch.startswith("--- a/solution.py\n+++ b/solution.py\n@@ "))
    with TemporaryDirectory() as tmp:
        repo = GitHubFixture(Path(tmp), sources(issue), repository_full_name=issue["repository"],
                             repository_id=REPOSITORY_ID)
        require(repo.base_sha == bundle["base_commit"])
        git = repo._git
        git("read-tree", repo.base_sha)
        git("apply", "--cached", "--whitespace=nowarn", "-", input=patch.encode())
        require(git("write-tree").decode().strip() == bundle["tree"])
        source = git("cat-file", "blob", ":solution.py").decode()
        require(patch_text(task.before, source) == patch and digest(source) == bundle["source_sha256"])
        edit = WorkspaceEdit(task.path, digest(task.before), source)
        generation = bundle["generation"]
        require(content_digest(edit.to_dict()) == generation["candidate_digest"])
        require(generation["response_sha256"] == generation["local_inference"]["response_sha256"])
        require(all(re.fullmatch("[0-9a-f]{64}", key) for key in (
            generation["response_sha256"], generation["request_sha256"], bundle["test_evidence_digest"],
            bundle["snapshot_digest"])))
        require(re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", bundle["committed_at"]))
        require(_uuid(bundle["delivery_id"]))
        identity = {"name": "AetherOS Fixture", "email": "fixture@example.invalid",
                    "date": bundle["committed_at"]}
        commit = repo._write_commit({"tree": bundle["tree"], "parents": [repo.base_sha],
                                     "author": identity, "committer": identity,
                                     "message": "fix: " + task.slug + "\n\nAetherOS-Delivery: " + bundle["delivery_id"]})
        require(commit == bundle["draft_commit"])
        usage = generation["usage"]
        require(all(type(usage[k]) is int and usage[k] > 0 for k in (
            "prompt_tokens", "completion_tokens", "total_tokens"))
                and usage["completion_tokens"] <= 1024 and usage["total_tokens"] <= 8192
                and usage["prompt_tokens"] + usage["completion_tokens"] == usage["total_tokens"])
        return task, source


def verify(bundle, image):
    task, source = restore(bundle)
    result = {"source_sha256": digest(source), "clean_index": True, "image": image}
    backend = DockerTestBackend(image)
    for suite in ("development", "independent"):
        row = grade(task, source, backend, suite=suite)
        result[suite] = {k: getattr(row, k) for k in
                         ("status", "reason", "matched", "total", "suite_sha256", "duration_ms")}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--test-image-id", required=True)
    args = parser.parse_args()
    try:
        with args.input.open("rb") as stream:
            data = stream.read(262145)
        require(len(data) <= 262144)
        result = verify(parse_protocol_json(data), args.test_image_id)
    except Exception:
        print(json.dumps({"status": "blocked"}))
        return 1
    print(json.dumps(result, indent=2))
    return int(any(result[s]["status"] != "passed" for s in ("development", "independent")))


if __name__ == "__main__":
    sys.exit(main())
