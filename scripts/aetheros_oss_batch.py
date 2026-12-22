"""Offline historical pilot. Only generate and recover use the pinned local Qwen runtime."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history.pilot_batch import generate, recover, rerender
from aetheros.history.pilot_review import review, verify
from aetheros.integrations.hermes.workspace_client import parse_protocol_json


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_subparsers(required=True, dest="mode")
    for name in ("generate", "recover", "rerender", "review", "verify"):
        sub = modes.add_parser(name, allow_abbrev=False)
        sub.add_argument("--humanize", type=Path, required=True)
        sub.add_argument("--comfy", type=Path, required=True)
        if name != "generate":
            sub.add_argument("--batch-sha256", required=True)
        if name != "verify":
            sub.add_argument("--run", type=Path, required=True)
        if name == "generate":
            sub.add_argument("--version", type=int, choices=(1, 2), required=True)
        if name in ("recover", "rerender"):
            sub.add_argument("--original", type=Path, required=True)
        if name == "review":
            sub.add_argument("--export", type=Path, required=True)
        if name == "verify":
            sub.add_argument("--report", type=Path, required=True)
            sub.add_argument("--bundle", type=Path)
    args = parser.parse_args()
    repos = {"python-humanize/humanize": args.humanize, "Comfy-Org/ComfyUI": args.comfy}
    if args.mode == "generate":
        result = asyncio.run(generate(repos, args.run, args.version))
    elif args.mode == "recover":
        result = asyncio.run(recover(repos, args.original, args.batch_sha256, args.run))
    elif args.mode == "rerender":
        result = rerender(repos, args.original, args.batch_sha256, args.run)
    elif args.mode == "review":
        result = review(repos, args.run, args.batch_sha256, args.export)
    else:
        report = parse_protocol_json(args.report.read_bytes())
        result = verify(repos, report, args.batch_sha256, args.bundle)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
