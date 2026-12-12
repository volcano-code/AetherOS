"""Verify the Phase 1.10 files and replay the exact same authenticated JSON bytes."""

from hashlib import sha256
import os
from pathlib import Path
import stat

from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from scripts import aetheros_retrieval as retrieval


EVIDENCE = Path(__file__).resolve().parents[1] / "docs/evidence/phase1-10"
MANIFEST_SHA256 = "cb345a2ee39b7e98b3b104dd0d002af5b47f5212309cf1993713ba1e5c1c260b"
LIMITS = {"comparison.json": 512 * 1024, "report.html": 512 * 1024, "preview.png": 1024 * 1024}


def _read(directory: int, name: str, limit: int, expected: str) -> bytes:
    # Opening a substituted FIFO must not stall offline release checks.
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(name, flags, dir_fd=directory)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise ValueError("invalid artifact")
        raw = stream.read(limit + 1)
    if len(raw) != info.st_size or sha256(raw).hexdigest() != expected:
        raise ValueError("artifact drift")
    return raw


def _verified(folder: Path) -> tuple[dict, str]:
    directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        manifest = parse_protocol_json(_read(directory, "verification.json", 65536, MANIFEST_SHA256))
        hashes = manifest["sha256"]
        if type(hashes) is not dict or hashes.keys() != LIMITS.keys():
            raise ValueError("unexpected artifact list")
        artifacts = {name: _read(directory, name, limit, hashes[name])
                     for name, limit in LIMITS.items()}
    finally:
        os.close(directory)

    record = parse_protocol_json(artifacts["comparison.json"])
    source = manifest["source"]
    if (record["commit"] != source["commit"] or record["image_id"] != manifest["image_id"]
            or record["hermes"] != source["hermes_gitlink"]):
        raise ValueError("inconsistent experiment identity")
    retrieval.replay(record)
    return record, hashes["comparison.json"]


def load_verified(folder: Path) -> dict:
    """Provide the complete verified record to local analysis only."""
    return _verified(folder)[0]


def verify_retrieval(folder: Path) -> dict:
    """Export only the measurement commit, file digest and recomputed call counts."""
    try:
        record, digest = _verified(folder)
        return {"status": "passed", "commit": record["commit"], "sha256": digest,
                **{k: record["transport"][k] for k in ("calls", "matched", "searches", "reads")}}
    except Exception:
        return {"status": "failed"}
