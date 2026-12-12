"""Build a local child of the approved model image without package resolution.

Only the files named in the six pinned wheel RECORDs may enter the image.
These hashes authenticate extracted file sets, not original zip encodings.
"""

import argparse
from base64 import urlsafe_b64encode
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from aetheros.integrations.hermes.proposal_runtime import LOCK, bridge_digest  # noqa: E402
from aetheros.integrations.hermes.source import EXPECTED_HERMES_SHA  # noqa: E402

RECORDS = {
    "sse-starlette==3.7.0": "993e160356dbc6e506219ceafe01fa95f7192af027edaadcbee1cb30f2cbe5cf",
    "opentelemetry-api==1.45.2": "4a028c0bf15491f1c93f57acd4eb27580568ee078e9371a14d362bdd304f7089",
    "mcp==2.3.0": "a4dab56b0dd0e141d5464695bec61a21135dadcc1413f74c5d0470c219e7dafd",
    "mcp-types==2.3.0": "bb2c8e929672452177f0a9bc359819a879c9371ed79cba96effeab6557c38380",
    "httpcore2==2.15.1": "1eec8e2a1cf9b102c48cbad460ee08dc9849022a47a331a1e64386074f0e5a27",
    "httpx2==2.15.1": "adb794a19b178f8503e0ab98b1912a6728d119f1c61b8c6ee85b173ac27e5bcf",
}
SOURCES = {f"scripts/ci/retrieval_{part}.py": f"retrieval_{part}.py"
           for part in ("runner", "hermes", "server")}
SOURCES.update({f"aetheros/retrieval/{part}.py": f"aetheros/retrieval/{part}.py"
                for part in ("index", "protocol")})
SOURCES["tests/test_retrieval_hermes.py"] = "test_retrieval_hermes.py"
ENTRY = ["/opt/python/bin/python", "-IB", "/opt/probe/retrieval_runner.py"]


def source_digest(staged=None):
    files = {p: sha256((ROOT / p if staged is None else staged / dest).read_bytes()).hexdigest()
             for p, dest in SOURCES.items()}
    return sha256(json.dumps([files, RECORDS, ENTRY], sort_keys=True).encode()).hexdigest()


def stage_wheel(directory, dest, digest):
    record, = directory.glob("*.dist-info/RECORD")
    raw = record.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError("unrecognized distribution RECORD")
    for name, code, length in csv.reader(raw.decode().splitlines()):
        if Path(name).is_absolute() or ".." in Path(name).parts:
            raise ValueError("invalid distribution path")
        item = directory / name
        if item == record:
            data = raw
        else:
            data = item.read_bytes()
            actual = urlsafe_b64encode(sha256(data).digest()).decode().rstrip("=")
            if code != "sha256=" + actual or str(len(data)) != length:
                raise ValueError("cache integrity failure")
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as output:
            output.write(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--cache", type=Path, default=Path.home() / ".cache/uv")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not re.fullmatch("sha256:[0-9a-f]{64}", args.base) or args.output.exists():
        parser.error("provide a local image ID and new output path")
    with TemporaryDirectory() as tmp:
        context = Path(tmp) / "context"
        docker = ["/usr/bin/docker", "--host=unix:///var/run/docker.sock", "--config", tmp]
        image, = json.loads(subprocess.check_output(docker + ["image", "inspect", args.base]))
        labels = image["Config"]["Labels"]
        if (image["Id"] != args.base or labels.get("io.aetheros.hermes") != EXPECTED_HERMES_SHA
                or labels.get("io.aetheros.bridge") != bridge_digest()
                or labels.get("io.aetheros.lock") != LOCK):
            parser.error("use the trusted local proposal image")
        for spec, digest in RECORDS.items():
            name, release = spec.split("==")
            paths = [args.cache / spec, *args.cache.glob(
                f"wheels-v*/pypi/{name}/{release}-py3-none-any"
            )]
            source = next((p for p in paths if p.is_dir()), None)
            if source is None:
                parser.error(f"missing offline wheel tree for {spec}")
            stage_wheel(source, context / "mcp", digest)
        for name, dest in SOURCES.items():
            target = context / "probe" / dest
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((ROOT / name).read_bytes())
        (context / "Dockerfile").write_text(
            f"FROM {args.base}\nCOPY mcp /opt/mcp\nCOPY probe /opt/probe\n"
            "ENV HOME=/tmp HERMES_HOME=/tmp/hermes\nWORKDIR /tmp\n"
            f"ENTRYPOINT {json.dumps(ENTRY)}\n"
        )
        subprocess.run(docker + ["build", "--network=none", "--pull=false",
                       "--label", "io.aetheros.retrieval=" + source_digest(context / "probe"),
                       "--iidfile", str(Path(tmp) / "image.id"), str(context)],
                       check=True, env={"PATH": "/usr/bin:/bin", "DOCKER_BUILDKIT": "0"})
        with args.output.open("x") as out:
            out.write((Path(tmp) / "image.id").read_text())


if __name__ == "__main__":
    main()
