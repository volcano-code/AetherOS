"""Activate existing, pinned Ollama assets after one networkless readiness check."""

from dataclasses import asdict
import json
from pathlib import Path

from aetheros.history import fourteen_model as models
from aetheros.history.admission import require, save_new
from aetheros.history.snapshot import digest
from aetheros.history.ten_model import obj


def readiness():
    return dict(
        stage="ready",
        system="Check Python addition. Reply in JSON.",
        context="What is 4 + 5?",
        schema=obj(value=dict(type="string", enum=["9", "20"])),
    )


def validate(record):
    profile = models.Profile(**record["profile"])
    root = Path(record["root"])
    client = models.transport(profile, root)
    client._mounts(profile.arm)
    session = record["session"]
    require(
        session["removed"]
        and session["exited"]
        and session["arm"] == profile.arm
        and record["turn"]["version"] == session["version"],
        "model session failed",
    )
    answer, error = client.verify(readiness(), record["turn"], profile.arm)
    require(not error and answer == dict(value="9"), "model not ready")
    return profile, root


async def deploy(root, profile, output):
    root = Path(root).resolve(strict=True)
    client = models.transport(profile, root)
    async with client.session(profile.arm) as (complete, session):
        turn = await complete(readiness())
    record = dict(profile=asdict(profile), root=str(root), session=session, turn=turn)
    validate(record)
    save_new(Path(output), record)


def load(path):
    return validate(json.loads(Path(path).read_bytes()))


def inventory(root):
    library = Path(root) / "manifests/registry.ollama.ai/library"
    return {
        f"{p.parent.name}:{p.name}": digest(p.read_bytes())
        for p in sorted(library.glob("*/*"))
        if p.is_file() and not p.is_symlink() and p.stat().st_size < 1024 * 1024
    }
