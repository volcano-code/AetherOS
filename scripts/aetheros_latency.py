#!/usr/bin/env python3
"""Measure or verify same-input development replays. Model responses are always archived."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import development_latency as latency  # noqa: E402
from aetheros.history.admission import require, save_new  # noqa: E402
from aetheros.history.twenty import load  # noqa: E402


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=["measure", "verify"])
    cli.add_argument("--folder", type=Path, default=Path("docs/evidence/r4-23/latency"))
    cli.add_argument("--roots", nargs="+", type=Path)
    args = cli.parse_args(argv)
    if args.action == "measure":
        if not args.roots:
            cli.error("provide the four authorized parents with --roots")
        roots = {p.name.removesuffix(".git"): p for p in args.roots}
        asyncio.run(latency.measure(roots, args.folder))
    _, batch = latency.fixed()
    result = latency.summarize(batch, {k: load(args.folder / (k + ".json")) for k in latency.TASKS})
    summary = args.folder / "summary.json"
    if args.action == "measure" and not summary.exists():
        save_new(summary, result)
    require(load(summary) == result, "latency report changed")
    print(json.dumps({k: v for k, v in result.items() if k not in ("modes", "archived_model_ms")}))


if __name__ == "__main__":
    main()
