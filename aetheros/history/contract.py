"""Run the complete pinned module in Docker. Keep expected values in the host."""

from pathlib import Path
import re
import tempfile
from uuid import uuid4

from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.ledger.models import canonical_json
from aetheros.testing.backend import DockerTestBackend
from aetheros.testing.snapshot import SnapshotStore
from aetheros.workspaces.files import WorkspaceSpec
from .snapshot import TARGET, digest

TEST_IMAGE = "sha256:5c801d7062c6effeeeb24f12f1865568c059304864377eabd9b786212a4588f8"
# mtime, ctime and expected integer milliseconds. Deliberately different clocks.
CASES = {
    "regression": ((1700000000.125, 1700000123.875, 1700000000125, 1700000123875),
                   (1.9999, 0.0009, 1999, 0)),
    "independent": ((0.0, 0.0, 0, 0), (0.001, 0.501, 1, 501),
                    (42.9876, 8.7659, 42987, 8765), (2147483648.25, 123.5, 2147483648250, 123500),
                    (3.0001, 4.0999, 3000, 4099)),
}
DRIVER = '''import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

# No Web server, GPU or ComfyUI configuration is needed for this function.
for name, attrs in (("aiohttp", ["web"]), ("comfy.cli_args", ["args"]),
                    ("folder_paths", []), ("app.app_settings", ["AppSettings"])):
    sys.modules[name] = module = ModuleType(name)
    for attr in attrs:
        setattr(module, attr, object())
from app.user_manager import get_file_info


class Contract(unittest.TestCase):
    def test_observations(self):
        observations = []
        with tempfile.TemporaryDirectory() as root:
            for i, (m, c) in enumerate(INPUTS):
                path = Path(root) / "nested" / f"文件 {i}.txt"
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(b"x" * i)
                with patch("os.path.getmtime", return_value=m), patch("os.path.getctime", return_value=c):
                    observations.append(get_file_info(str(path), root))
        print(json.dumps(observations, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
'''


def driver(suite):
    pairs = [(m, c) for m, c, _, _ in CASES[suite]]
    return f"INPUTS = {pairs!r}\n" + DRIVER


def expected(suite, original):
    return [dict(path=f"nested/文件 {i}.txt", size=i, modified=m if original else ms,
                 created=c if original else cs)
            for i, (m, c, ms, cs) in enumerate(CASES[suite])]


def contract():
    return {key: digest(canonical_json([driver(key), expected(key, False)]).encode())
            for key in CASES}


def assess(stdout, suite, original):
    observations = parse_protocol_json(stdout.encode())
    wanted = expected(suite, False)
    if (type(observations) is not list or len(observations) != len(wanted)
            or canonical_json(observations) + "\n" != stdout):
        raise ValueError("invalid observations")
    if original and observations != expected(suite, True):
        raise ValueError("unexpected original behavior")
    matched = sum(canonical_json(x) == canonical_json(y)
                  for x, y in zip(observations, wanted, strict=True))
    if original and matched:
        raise ValueError("unexpected baseline match")
    return {"matched": matched, "total": len(wanted), "observed_sha256": digest(stdout.encode())}


def run_module(module: bytes, target: str, script: str, image: str, *, init: bytes | None = None):
    """Observe one approved module in a fresh snapshot. Expected results stay on the host."""
    if (not re.fullmatch(r"[A-Za-z_]\w*/[A-Za-z_]\w*\.py", target, re.ASCII)
            or target.startswith("tests/") or target.endswith("/__init__.py")):
        raise ValueError("invalid module target")
    run_id = str(uuid4())
    backend = DockerTestBackend(image)
    with tempfile.TemporaryDirectory(prefix="contract-") as folder:
        base = Path(folder)
        source = base / "input"
        files = {"tests/__init__.py": b"", "tests/test_contract.py": script.encode()}
        if init is not None:
            files[str(Path(target).with_name("__init__.py"))] = init
        for name, contents in {target: module, **files}.items():
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(contents)
        spec = WorkspaceSpec(source, (target,), "historical-replay", read_only_paths=tuple(files))
        store = SnapshotStore(base / "snapshots")
        revision = store.revision_for(spec)
        snapshot = store.capture(spec, run_id=run_id, expected_revision=revision)
        store.validate(snapshot)
        result = backend.run(run_id=run_id, snapshot_root=snapshot.root)
        store.validate(snapshot)
        if (result.run_id != run_id or result.image_id != image or result.oom_killed
                or result.backend_digest != backend.digest or result.exit_code != 0
                or result.status != "passed" or not result.termination_confirmed
                or not result.cleanup_confirmed):
            raise ValueError("isolated observation failed")
        return result.stdout, dict(run_id=run_id, revision=revision,
                                   duration_ms=result.duration_ms, backend_digest=backend.digest)


def run_suite(root: Path, suite: str, *, original=False):
    stdout, meta = run_module((root / TARGET).read_bytes(), TARGET, driver(suite), TEST_IMAGE,
                              init=(root / "app/__init__.py").read_bytes())
    return dict(assess(stdout, suite, original), suite=suite, **meta)
