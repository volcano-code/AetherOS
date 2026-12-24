"""Generate a reviewable local patch from a trusted Git snapshot and public function examples."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import fourteen_model as models
from aetheros.history.admission import save_new
from aetheros.workbench.local_repository import Repository
from aetheros.workbench.local_search import propose


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--repo", required=True, help="trusted local repository[::40-hex-commit]")
    cli.add_argument("--issue", required=True)
    cli.add_argument("--symbol")
    cli.add_argument("--examples", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    choice = cli.add_mutually_exclusive_group(required=True)
    choice.add_argument("--model", choices=["q8", "r32", "grammar"])
    choice.add_argument("--coder", nargs=2, metavar=("LOCAL_TAG", "MANIFEST_SHA256"))
    cli.add_argument("--model-root", type=Path)
    args = cli.parse_args()
    if args.model_root and not args.coder:
        cli.error("--model-root requires --coder")
    if args.output.exists() or args.examples.stat().st_size > 16384:
        cli.error("choose a new report and examples up to 16 KiB")
    if args.coder:
        profile = models.Profile("coder", *args.coder)
    else:
        profile = next((p for p in models.BASELINES if p.arm == args.model), None)
    repo = Repository.open(args.repo)
    rows = json.loads(args.examples.read_bytes())
    report = asyncio.run(propose(repo, args.issue, rows, profile, args.model_root, args.symbol))
    save_new(args.output, report)
    print(report["status"], report["citation"]["symbol"], len(report["search"]["attempts"]))


if __name__ == "__main__":
    main()
