"""Freeze input contracts, grade historical controls offline or check the public receipts."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history.admission import freeze, replay, run, save_new
from aetheros.history.admit_catalog import DOTENV_IMAGE, PYTEST_IMAGE
from aetheros.history.admit_runner import fingerprint
from aetheros.history.snapshot import digest
from aetheros.integrations.hermes.workspace_client import parse_protocol_json


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_subparsers(dest="mode", required=True)
    for mode in ("freeze", "run", "replay"):
        command = modes.add_parser(mode, allow_abbrev=False)
        command.add_argument("--plan", required=True, type=Path)
        if mode != "replay":
            command.add_argument("--repos", type=Path, required=True)
        if mode == "freeze":
            command.add_argument("--pytest-image", default=PYTEST_IMAGE)
            command.add_argument("--dotenv-image", default=DOTENV_IMAGE)
        else:
            command.add_argument("--protocol-sha256", required=True)
        if mode == "run":
            command.add_argument("--output", type=Path, required=True)
        if mode == "replay":
            command.add_argument("--report", type=Path, required=True)
            command.add_argument("--report-sha256", required=True)

    args = parser.parse_args()
    if args.mode == "freeze":
        plan = freeze(args.repos, args.pytest_image, args.dotenv_image)
        save_new(args.plan, plan)
        return dict(protocol_sha256=fingerprint(plan))
    plan = parse_protocol_json(args.plan.read_bytes())
    if args.mode == "run":
        summary = run(args.repos, plan, args.protocol_sha256, args.output)
        return dict(summary, report_sha256=digest((args.output / "report.json").read_bytes()))
    raw = args.report.read_bytes()
    if digest(raw) != args.report_sha256:
        raise ValueError("changed admission receipts")
    return replay(plan, args.protocol_sha256, parse_protocol_json(raw))


if __name__ == "__main__":
    print(json.dumps(main(), indent=2))
