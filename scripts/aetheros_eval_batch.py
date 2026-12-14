#!/usr/bin/env python3
"""Run all public offline controls once, or verify a saved report without execution."""

from __future__ import annotations

import argparse
from functools import partial
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.evaluation.batch import collect, replay  # noqa: E402
from aetheros.integrations.hermes.proposal_runtime import DOCKER_ENV, _command  # noqa: E402
from aetheros.integrations.hermes.source import verify_hermes_checkout  # noqa: E402
from aetheros.integrations.hermes.workspace_client import parse_protocol_json  # noqa: E402
from aetheros.testing.backend import DockerTestBackend  # noqa: E402
from scripts.aetheros_eval_split import AGENT_SHA, PREVIOUS_SHA, RUNTIME_SHA, check_public  # noqa: E402
from scripts.ci.evaluation_trial import HERMES, run_trial  # noqa: E402


def revision():
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True, timeout=15,
                                       stderr=subprocess.DEVNULL).strip()
    return git("rev-parse", "HEAD"), bool(git("status", "--porcelain", "--", ".", ":(exclude)artifacts"))


def preflight(args):
    """Inspect immutable local images only. Never pull, switch engines or load API keys."""
    verify_hermes_checkout(HERMES)
    if not args.hermes_python.is_file() or not os.access(args.hermes_python, os.X_OK):
        return False
    subprocess.run(
        [str(args.hermes_python.absolute()), "-I", "-B", "-c",
         "import sys, ruamel.yaml; sys.exit(sys.version_info[:2] != (3, 14))"],
        check=True, env=DOCKER_ENV, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, timeout=10,
    )
    with tempfile.TemporaryDirectory() as config:
        for image in (args.image_id, args.test_image_id):
            raw = subprocess.check_output(
                _command(config, "image", "inspect", "--format", "{{.Id}}", image),
                stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=DOCKER_ENV, timeout=10,
            )
            if raw.strip() != image.encode():
                return False
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Plan, collect, freeze and independently grade all ten tasks")
    run.add_argument("--image-id", required=True)
    run.add_argument("--test-image-id", required=True)
    run.add_argument("--hermes-python", type=Path, default=Path(sys.executable))
    run.add_argument("--output", type=Path, required=True, help="New file, never overwritten on rerun")
    commands.add_parser("replay", help="Verify a completed report and recompute its summary").add_argument(
        "--input", type=Path, required=True,
    )
    args = parser.parse_args(argv)
    try:
        manifest = check_public()["development_manifest_sha256"]
        if args.command == "run":
            commit, dirty = revision()
            backend = DockerTestBackend(args.test_image_id)
            context = {"model_image_id": args.image_id, "commit": commit, "dirty": dirty,
                       "manifest_sha256": RUNTIME_SHA}
            trial = partial(run_trial, image_id=args.image_id, test_image_id=args.test_image_id,
                            hermes_python=args.hermes_python.absolute())
            report = collect(args.output, context, backend, trial, preflight=lambda: preflight(args))
        else:
            with args.input.open("rb") as file:
                raw = file.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ValueError
            report = parse_protocol_json(raw)
            if report["context"]["manifest_sha256"] not in (manifest, PREVIOUS_SHA, AGENT_SHA, RUNTIME_SHA):
                raise ValueError
        summary = replay(report)
        print(json.dumps({"operation": args.command, "status": report["status"],
                          "scope": report["scope"], "summary": summary}, sort_keys=True))
        return int(args.command == "run" and report["status"] != "passed")
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    except Exception:
        print("blocked", args.command, "batch_verification_failed", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
