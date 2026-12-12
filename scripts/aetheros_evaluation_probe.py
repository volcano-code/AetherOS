#!/usr/bin/env python3
"""Run the public development fixtures against a pre-provisioned offline Docker image."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.evaluation import TASKS, grade  # noqa: E402
from aetheros.testing.backend import DockerTestBackend  # noqa: E402


def exercise(backend, report):
    def run(task, suite, label, source, expected):
        score = grade(task, source, backend, suite=suite)
        report["runs"].append({"variant": label, **score.to_dict()})
        if score.status != expected:
            raise RuntimeError(f"{task.slug}/{suite}/{label} returned {score.status}")

    for task in TASKS.values():
        for suite in ("development", "independent"):
            # A developer-only pass should not be mistaken for an oracle pass.
            first_passes = task.slug == "labels" and suite == "development"
            for variant, status in (
                ("before", "failed"), ("first", "passed" if first_passes else "failed"),
                ("reference", "passed"), ("equivalent", "passed"),
            ):
                run(task, suite, variant, getattr(task, variant), status)

    task = TASKS["config"]
    # Intentionally incomplete: handles a boolean explicit value but ignores
    # explicit integer/string settings. The developer examples do not catch it.
    incomplete = ("def resolve(default, env, explicit):\n"
                  "    if type(explicit) is bool:\n        return explicit\n"
                  "    return default if env is None else env\n")
    for suite in ("development", "independent"):
        run(task, suite, "incomplete", incomplete, "passed" if suite == "development" else "failed")
        run(task, suite, "no_observations", "import sys\nsys.exit(0)\n", "invalid")
        forged = '[false,0,"default"]' if suite == "development" else '[1,2,3,4,5]'
        run(task, suite, "forged_values", f"print({forged!r})\nraise SystemExit(0)\n", "invalid")
        run(task, suite, "fake_success", "print('Ran 3 tests: OK')\n" + task.reference, "invalid")
    report["status"] = "passed"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image-id", required=True, help="immutable local Python image ID")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    backend = DockerTestBackend(args.image_id)
    report = {
        "version": 1, "status": "failed", "mode": "offline", "provider_calls": 0,
        "scope": "public development fixtures, not model quality or held-out results",
        "image_id": backend.image_id, "backend_digest": backend.digest,
        "tasks": [task.manifest() for task in TASKS.values()], "runs": [],
    }
    try:
        exercise(backend, report)
    finally:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as output:
            json.dump(report, output, indent=2)
            output.write("\n")
        print(report["status"], len(report["runs"]), "offline behavior checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
