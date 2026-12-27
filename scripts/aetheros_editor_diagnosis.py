"""Separate postmortem of published fixes. No answer is supplied to a generator."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import editor_diagnosis as diagnostic, blind_score  # noqa: E402
from aetheros.history.admission import save_new  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("create", "verify", "replay"))
    parser.add_argument("--roots", nargs="+", type=Path)
    args = parser.parse_args()
    roots = {r.name.removesuffix(".git"): r for r in args.roots or []}
    if args.action != "verify" and (not roots or len(roots) != len(args.roots)):
        parser.error("supply all local Git histories")
    path = blind_score.EV / "diagnosis.json"
    result = diagnostic.diagnose(roots if args.action != "verify" else None)
    if args.action == "create":
        save_new(path, result)
    else:
        blind_score.same(result, blind_score.read(path))
    print(json.dumps(result["counts"]))


if __name__ == "__main__":
    main()
