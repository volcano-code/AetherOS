"""Offline admission of humanize #320. No generated patches and no Git remote operations."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history.humanize_contract import (
    BASELINE_FAILURES,
    FIX,
    LICENSE,
    NEW,
    OLD,
    PARENT,
    PROBES,
    TARGET,
    TEST,
    TREES,
    isolated,
    require,
    snapshot_files,
    upstream_grade,
    DRIVER as DRIVER,
    MODULES as MODULES,
    subprocess as subprocess,
)
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.testing.backend import DockerTestBackend


def assess(data, commit):
    require(commit in TREES, "runner")
    baseline = commit == PARENT
    require(data["observed"] == (OLD if baseline else NEW), "unexpected_behavior")
    return upstream_grade(data, expected_failures=BASELINE_FAILURES if baseline else [])


def observe(backend, repo, commit):
    files = snapshot_files(repo, commit)
    result, revision = isolated(backend, files)
    row = assess(parse_protocol_json(result.stdout.encode()), commit)
    return dict(
        commit=commit,
        tree=TREES[commit],
        module_sha256=sha256(files[TARGET]).hexdigest(),
        run_id=result.run_id,
        revision=revision,
        duration_ms=result.duration_ms,
        **row,
    )


def verify(repo, image):
    backend = DockerTestBackend(image)
    runs = [observe(backend, repo, commit) for _ in range(2) for commit in (PARENT, FIX)]
    require(
        len({r["collection_sha256"] for r in runs}) == 1 and len({r["run_id"] for r in runs}) == 4,
        "repetitions",
    )
    return dict(
        pilot="P0",
        source="https://github.com/python-humanize/humanize/pull/320",
        mode="upstream_regression",
        status="verified",
        network="none",
        model_calls=0,
        image=image,
        backend_digest=backend.digest,
        licence_sha256=LICENSE,
        test_sha256=TEST,
        inputs=PROBES,
        runs=runs,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--test-image-id", required=True)
    args = parser.parse_args()
    print(json.dumps(verify(args.repo, args.test_image_id), indent=2))
