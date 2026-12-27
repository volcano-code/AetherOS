#!/usr/bin/env python3
"""Prepare or verify a Qwen3 pre-registration. No model pulls or remote requests."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import model_gate as gate  # noqa: E402
from aetheros.history.admission import save_new, require  # noqa: E402
from aetheros.history.admit_runner import fingerprint  # noqa: E402
from aetheros.history.twenty import load  # noqa: E402


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", choices=["capture", "freeze", "verify"])
    cli.add_argument("--evidence", type=Path, default=gate.EV)
    cli.add_argument("--ready", type=Path, help="Private result from aetheros_deploy_local.py")
    cli.add_argument("--prospective", type=Path, help="Check a registered blind plan")
    args = cli.parse_args(argv)
    root = args.evidence
    if args.command == "capture":
        if not args.ready:
            cli.error("provide the local Qwen3 readiness result")
        root.mkdir(exist_ok=True)
        snapshot = gate.capture(args.ready)
        save_new(root / "readiness.json", snapshot)
        print(fingerprint(snapshot))
        return
    data = load(root / "readiness.json")
    expected = gate.lock(data)
    path = root / "decision.json"
    if args.command == "freeze":
        save_new(path, expected)
    require(load(path) == expected, "changed model or candidate lock")
    if args.prospective:
        gate.verify_prospective(load(args.prospective), expected)
    print(
        json.dumps(
            dict(
                decision=fingerprint(expected), coder=expected["coder"], primary=expected["primary"]
            )
        )
    )


if __name__ == "__main__":
    main()
