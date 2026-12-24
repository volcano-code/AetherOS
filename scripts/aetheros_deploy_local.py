"""List or validate a single local model. Never pull a manifest or layer."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.workbench import local_deployment as local


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=local.models.eleven_model.local.ROOT)
    parser.add_argument("--model")
    parser.add_argument("--manifest-sha256")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    items = local.inventory(args.root)
    if not args.model:
        print(json.dumps(items, indent=2))
        return
    if (
        not args.output
        or args.output.exists()
        or not args.manifest_sha256
        or items.get(args.model) != args.manifest_sha256
    ):
        parser.error("expected an installed tag, exact manifest SHA-256 and new profile path")
    arm = next((p.arm for p in local.models.BASELINES if p.name == args.model), "coder")
    profile = local.models.Profile(arm, args.model, args.manifest_sha256)
    asyncio.run(local.deploy(args.root, profile, args.output))
    print("Verified", args.model, "in offline session")


if __name__ == "__main__":
    main()
