"""Per-profile instance of the frozen CPU transport. Never edit historical profile globals."""

from dataclasses import dataclass
import importlib.util
import json
from pathlib import Path
import re
from types import SimpleNamespace

from . import eleven_model
from .admission import require
from .snapshot import digest

WORKER = Path(__file__).with_name("fourteen_worker.py")
BUDGET = 96


@dataclass(frozen=True)
class Profile:
    arm: str
    name: str
    pin: str

    def __post_init__(self):
        if self.arm == "coder":
            require(
                re.fullmatch(r"qwen(?:2\.5|3)-coder:[a-z0-9][a-z0-9._-]{0,63}", self.name)
                and re.fullmatch("[a-f0-9]{64}", self.pin),
                "expected a pinned local Qwen Coder",
            )
        else:
            require(
                eleven_model.PROFILES.get(self.arm) == (self.name, self.pin), "unknown local model"
            )


def transport(profile, root=None):
    # The earlier experiment pins the bytes of eleven_model.py and its worker.
    # Instantiate a private namespace so concurrent profiles cannot change that experiment.
    spec = importlib.util.spec_from_file_location(
        __package__ + "._transport14", eleven_model.__file__
    )
    client = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(client)
    original = client.local
    local = SimpleNamespace(**vars(original))
    local.ROOT = Path(root).resolve(strict=True) if root else original.ROOT
    local.CMD = [*original.CMD, profile.name, profile.pin]
    client.local = local
    client.WORKER = WORKER
    client.PROFILES = {profile.arm: (profile.name, profile.pin)}
    client.LIMIT = BUDGET
    client.OPTIONS = dict(client.OPTIONS, num_predict=BUDGET)
    base = client._mounts

    def mounts(arm):
        name = client.manifest(profile.name)
        path = local.ROOT / name
        require(
            path.resolve(strict=True) == path and digest(path.read_bytes()) == profile.pin,
            "manifest mismatch",
        )
        data = json.loads(path.read_bytes())
        layers = [data["config"], *data["layers"]]
        require(
            1 < len(layers) <= 32
            and all(
                re.fullmatch("sha256:[a-f0-9]{64}", v["digest"])
                and type(v["size"]) is int
                and v["size"] > 0
                for v in layers
            ),
            "invalid offline layers",
        )
        paths = base(arm)
        paths["/opt/session_worker.py"] = eleven_model.WORKER.resolve(strict=True)
        return paths

    client._mounts = mounts
    return client


BASELINES = tuple(Profile(k, *eleven_model.PROFILES[k]) for k in ("q8", "r32"))
