#!/usr/bin/env python3
"""Validate retrieval v2. Only the offline host can verify or seal private bytes."""

import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import sys
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.evaluation.split import private_bytes  # noqa: E402
from aetheros.integrations.hermes.workspace_client import parse_protocol_json  # noqa: E402
from aetheros.retrieval.v2.corpus import (  # noqa: E402
    FAMILIES, MAX_DOCUMENT, VARIANTS, decode, profile, require,
)
from aetheros.retrieval.v2.split import screen  # noqa: E402
from aetheros.workspaces.files import _open_absolute_directory  # noqa: E402


DATA = ROOT / "evals/retrieval/v2"
DEV = DATA / "development.json"
LOCK = DATA / "holdout.lock.json"
PROTOCOL = DATA / "PROTOCOL.md"
LOCK_SHA256 = "82adb5757bb820c39fc35a9da5730f1e17700afba8807520167f563d881b3b50"


def document(data):
    return (json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()


def _public(path):
    directory = _open_absolute_directory(path.parent)
    try:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        fd = os.open(path.name, flags, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= MAX_DOCUMENT)
            data = stream.read(MAX_DOCUMENT + 1)
            require(len(data) == info.st_size)
            return data
    finally:
        os.close(directory)


def read_private(path: Path) -> bytes:
    resolved = path.expanduser().resolve()
    require(not resolved.is_relative_to(ROOT))
    require(not any(os.path.lexists(parent / ".git") for parent in resolved.parents))
    return private_bytes(path)


def _lock(dev: bytes, protocol: bytes, digest: str):
    return {"version": 2, "split": "holdout", "families": FAMILIES,
            "queries": FAMILIES * len(VARIANTS), "sha256": digest,
            "development_sha256": sha256(dev).hexdigest(),
            "protocol_sha256": sha256(protocol).hexdigest()}


def _summary(families):
    profiles = [profile(f) for f in families]
    sizes = [c["gold_bytes"] for p in profiles for c in p["contexts"].values()]
    return {
        "families": len(families), "queries": len(sizes),
        "categories": dict(Counter(p["category"] for p in profiles)),
        "gold_statements": sum(p["gold_count"] for p in profiles),
        "excluded_statements": sum(p["statements"] - p["gold_count"] for p in profiles),
        "min_gold_context_bytes": min(sizes), "max_gold_context_bytes": max(sizes),
    }


def check(command, private_file=None):
    require(command in ("check", "verify", "seal"))
    dev, protocol = _public(DEV), _public(PROTOCOL)
    if command == "seal":
        # Only reconstruct the reviewed commitment. Never replace an existing lock.
        require(not os.path.lexists(LOCK))
        private = read_private(private_file)
        raw = document(_lock(dev, protocol, sha256(private).hexdigest()))
    else:
        raw = _public(LOCK)
    require(sha256(raw).hexdigest() == LOCK_SHA256)
    lock = parse_protocol_json(raw)
    require(document(_lock(dev, protocol, lock["sha256"])) == raw)
    families = decode(dev, "development")
    if command == "check":
        screen(families)
    else:
        if command == "verify":
            private = read_private(private_file)
        require(sha256(private).hexdigest() == lock["sha256"])
        screen(families, decode(private, "holdout"))
        if command == "seal":
            with LOCK.open("xb") as stream:
                stream.write(raw)
    return {"version": 2, "status": "passed", "development": _summary(families),
            "commitment": lock, "holdout_verified": command != "check",
            "model_calls": 0, "scores": None}


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's normal diagnostic would echo an invalid private path.
        raise ValueError("invalid arguments")


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    cmd = parser.add_subparsers(dest="command", required=True)
    cmd.add_parser("check", help="validate public data and the commitment only")
    for name in ("verify", "seal"):
        sub = cmd.add_parser(name, allow_abbrev=False)
        sub.add_argument("--private-file", type=Path, required=True)
    try:
        args = parser.parse_args(argv)
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            result = check(args.command, getattr(args, "private_file", None))
    except Exception:
        print(json.dumps({"status": "failed"}))
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
