"""Build the exact public replay kit from reviewed assets. No source tree traversal."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from importlib.util import module_from_spec, spec_from_file_location
from zipfile import ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
MEDIA = ROOT / "docs/evidence/r3-10"
spec = spec_from_file_location("r3_replay", MEDIA / "replay.py")
replay = module_from_spec(spec)
spec.loader.exec_module(replay)

NAME = "AetherOS-" + replay.VERSION + ".zip"


def encode(value):
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode()


def project(raw):
    if sha256(raw).hexdigest() != replay.REPORT:
        raise ValueError("expected frozen R3-08 report")
    report = json.loads(raw)
    rows = []
    for s in report["slots"]:
        if s["valid"] is not True or s["calls"] != 1:
            raise ValueError("incomplete slot")
        rows.append(
            dict(
                task=s["task"],
                arm=s["arm"],
                matched=s["matched"],
                total=s["total"],
                tokens=s["usage"]["total_tokens"],
            )
        )
    rows.sort(key=lambda r: (replay.TASKS.index(r["task"]), r["arm"]))
    if replay.summarize(rows) != replay.EXPECTED:
        raise ValueError("unexpected R3-08 result")
    return encode(rows)


def build(directory):
    files = {"pairs.json": project((MEDIA.parent / "r3-08/report.json").read_bytes())}
    for name in replay.ASSETS:
        if name in files:
            continue
        path = (ROOT if name == "LICENSE" else MEDIA) / name
        if path.is_symlink() or not path.is_file():
            raise ValueError("invalid asset: " + name)
        files[name] = path.read_bytes()
    hashes = {name: sha256(data).hexdigest() for name, data in files.items()}
    if hashes != json.loads((MEDIA / "approved.json").read_bytes()):
        raise ValueError("asset changed since review")
    files["manifest.json"] = encode(
        {
            "release": replay.VERSION,
            "source": replay.SOURCE,
            "hermes_gitlink": "f7e2898aaefc8f967dbf7345e3999a65672fe60e",
            "report_sha256": replay.REPORT,
            "files": hashes,
            "mode": "offline arithmetic only",
            "runtime": "CPython 3.12 or 3.13; stdlib",
        }
    )
    directory.mkdir(parents=True, exist_ok=True)
    dest = directory / NAME
    with ZipFile(dest, "w") as archive:
        for name, data in sorted(files.items()):
            entry = ZipInfo(name, (2026, 12, 18, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, data)
    digest = sha256(dest.read_bytes()).hexdigest()
    (directory / (NAME + ".sha256")).write_bytes(f"{digest}  {NAME}\n".encode())
    return digest


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    print(build(parser.parse_args().out))
