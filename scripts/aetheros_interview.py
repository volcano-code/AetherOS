#!/usr/bin/env python3
"""Four timed, scripted interview simulations using an offline Qwen candidate.

The second answer receives both the first reply and a fact card. These are
practice transcripts, never human participation or additional benchmark scores.
"""

import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import closeout, interviews as drill  # noqa: E402
from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.history.admit_runner import fingerprint  # noqa: E402
from aetheros.history.twenty import load  # noqa: E402


async def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", choices=("verify", "practice"))
    cli.add_argument("--folder", type=Path)
    args = cli.parse_args()
    require(fingerprint(closeout.results()) == drill.SNAPSHOT, "archive changed")
    generate = args.command == "practice"
    if generate:
        if not args.folder:
            cli.error("practice requires a fresh directory")
        args.folder.mkdir(mode=0o700)
    folder = args.folder or drill.TARGET
    seen = set()
    for key in drill.CARDS:
        path = folder / (key + ".json")
        if generate:
            save_new(path, await drill.practice(key))
        row = load(path)
        result = drill.verify(key, row)
        identity = row["session"]["session_sha256"]
        require(identity not in seen, "reused simulation")
        seen.add(identity)
        print(key, json.dumps(result), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
